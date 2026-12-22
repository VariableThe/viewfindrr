from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from monitor_desktop.backends import CameraError, GPhotoBackend, SonyRemoteApiBackend, SonySdkServerBackend


class SonyRemoteApiBackendTests(unittest.TestCase):
    def test_normalises_camera_endpoint(self) -> None:
        self.assertEqual(
            SonyRemoteApiBackend._normalise_endpoint("192.168.122.1"),
            "http://192.168.122.1/sony/camera",
        )
        self.assertEqual(
            SonyRemoteApiBackend._normalise_endpoint("http://camera.local:10000/sony"),
            "http://camera.local:10000/sony/camera",
        )
        self.assertEqual(
            SonyRemoteApiBackend._normalise_endpoint("http://camera.local/sony/camera"),
            "http://camera.local/sony/camera",
        )

    def test_parses_ssdp_headers_case_insensitively(self) -> None:
        headers = SonyRemoteApiBackend._parse_ssdp_headers(
            "HTTP/1.1 200 OK\r\nLOCATION: http://192.168.1.1/dd.xml\r\nST: sony\r\n\r\n"
        )
        self.assertEqual(headers["location"], "http://192.168.1.1/dd.xml")
        self.assertEqual(headers["st"], "sony")

    def test_flattens_available_values(self) -> None:
        values = SonyRemoteApiBackend._flatten([["Auto", ["100", "200"]], "400"])
        self.assertEqual(values, ["Auto", "100", "200", "400"])

    def test_zoom_actions_use_sony_remote_api_act_zoom(self) -> None:
        backend = SonyRemoteApiBackend("192.168.122.1")
        backend.available_api_names = {"actZoom"}
        calls: list[tuple[str, list[str]]] = []
        backend._call = lambda method, params: calls.append((method, params)) or {}  # type: ignore[method-assign]

        backend.action("zoom_in")
        backend.action("zoom_stop")

        self.assertEqual(calls, [("actZoom", ["in", "start"]), ("actZoom", ["in", "stop"])])

    def test_sony_remote_api_rejects_zoom_when_camera_does_not_advertise_it(self) -> None:
        backend = SonyRemoteApiBackend("192.168.122.1")

        with self.assertRaises(CameraError):
            backend.action("zoom_in")


class FakeGPhotoWidget:
    def __init__(
        self,
        value: object,
        choices: tuple[str, ...] = (),
        readonly: bool = False,
        value_range: tuple[float, float, float] | None = None,
    ) -> None:
        self.value = value
        self.choices = choices
        self.readonly = readonly
        self.value_range = value_range

    def get_value(self) -> object:
        return self.value

    def count_choices(self) -> int:
        return len(self.choices)

    def get_choice(self, index: int) -> str:
        return self.choices[index]

    def get_readonly(self) -> int:
        return int(self.readonly)

    def get_range(self) -> tuple[float, float, float] | None:
        return self.value_range


class FakeGPhotoCamera:
    """Counts full config fetches, which cost ~350-620 ms each on a ZV-E10."""

    def __init__(self, widgets: dict[str, FakeGPhotoWidget]) -> None:
        self.widgets = widgets
        self.full_config_fetches = 0

    def get_config(self) -> FakeGPhotoCamera:
        self.full_config_fetches += 1
        return self  # Stands in for the root widget of the whole tree.

    def get_child_by_name(self, name: str) -> FakeGPhotoWidget:
        return self.widgets[name]

    def get_single_config(self, name: str) -> FakeGPhotoWidget:
        if name not in self.widgets:
            raise RuntimeError("[-2] Bad parameters")  # python-gphoto2's error for an unknown name
        return self.widgets[name]


class GPhotoBackendTests(unittest.TestCase):
    def test_uses_camera_config_widget_names(self) -> None:
        self.assertEqual(GPhotoBackend._setting_widgets["iso"], "iso")
        self.assertEqual(GPhotoBackend._setting_widgets["shutter"], "shutterspeed")
        self.assertEqual(GPhotoBackend._setting_widgets["white_balance"], "whitebalance")

    def test_zoom_target_moves_within_reported_range(self) -> None:
        self.assertEqual(GPhotoBackend._zoom_target("zoom_in", 50, 0, 100, 1), 53.5)
        self.assertEqual(GPhotoBackend._zoom_target("zoom_out", 2, 0, 100, 1), 0)

    def test_setting_reads_fetch_only_the_widget_they_need(self) -> None:
        camera = FakeGPhotoCamera(
            {
                "iso": FakeGPhotoWidget("200", choices=("Auto ISO", "100", "200")),
                "shutterspeed": FakeGPhotoWidget("1/50", choices=("1/50",), readonly=True),
                "zoom": FakeGPhotoWidget(42, value_range=(0, 100, 1)),
                "autofocus": FakeGPhotoWidget(0),
            }
        )
        backend = GPhotoBackend()
        backend.camera = camera

        self.assertEqual(backend.available_values("iso"), ["Auto ISO", "100", "200"])
        self.assertEqual(backend.current_value("iso"), "200")
        self.assertTrue(backend.property_writable("iso"))
        self.assertFalse(backend.property_writable("shutter"))
        self.assertTrue(backend.supports_action("zoom_in"))
        self.assertEqual(backend.phone_actions(), ["zoom_out", "zoom_in", "focus"])
        self.assertEqual(backend.phone_setting("iso"), (["Auto ISO", "100", "200"], "200"))
        self.assertEqual(camera.full_config_fetches, 0)

    def test_missing_settings_read_as_unavailable_without_a_full_fetch(self) -> None:
        camera = FakeGPhotoCamera({})
        backend = GPhotoBackend()
        backend.camera = camera

        self.assertEqual(backend.available_values("aperture"), [])
        self.assertIsNone(backend.current_value("aperture"))
        self.assertFalse(backend.property_writable("aperture"))
        self.assertFalse(backend.supports_action("zoom_in"))
        self.assertEqual(backend.phone_actions(), [])
        self.assertEqual(backend.phone_setting("aperture"), ([], None))
        self.assertEqual(camera.full_config_fetches, 0)

    def test_legacy_binding_without_single_config_reads_the_full_tree(self) -> None:
        root = FakeGPhotoCamera({"iso": FakeGPhotoWidget("200", choices=("100", "200"))})
        backend = GPhotoBackend()
        backend.camera = SimpleNamespace(get_config=root.get_config)

        self.assertEqual(backend.available_values("iso"), ["100", "200"])
        self.assertEqual(backend.current_value("iso"), "200")
        self.assertEqual(root.full_config_fetches, 2)

    def test_unsupported_single_config_falls_back_but_transport_errors_do_not(self) -> None:
        class GPhoto2Error(Exception):
            def __init__(self, code: int) -> None:
                super().__init__(f"gphoto error {code}")
                self.code = code

        class Camera(FakeGPhotoCamera):
            error: Exception = GPhoto2Error(-6)

            def get_single_config(self, name: str) -> FakeGPhotoWidget:
                raise self.error

        camera = Camera({"iso": FakeGPhotoWidget("200", choices=("100", "200"))})
        backend = GPhotoBackend()
        backend.camera = camera
        binding = SimpleNamespace(GPhoto2Error=GPhoto2Error, GP_ERROR_NOT_SUPPORTED=-6)

        with patch("monitor_desktop.backends.gp", binding):
            self.assertEqual(backend.current_value("iso"), "200")
            self.assertEqual(camera.full_config_fetches, 1)

            camera.error = NotImplementedError()
            self.assertEqual(backend.current_value("iso"), "200")
            self.assertEqual(camera.full_config_fetches, 2)

            for failure in (GPhoto2Error(-2), TimeoutError("USB timeout"), OSError("disconnected")):
                with self.subTest(failure=failure):
                    camera.error = failure
                    self.assertIsNone(backend.current_value("iso"))
            self.assertEqual(camera.full_config_fetches, 2)


class SonySdkServerBackendTests(unittest.TestCase):
    def test_zoom_uses_documented_zoom_action_endpoint(self) -> None:
        backend = SonySdkServerBackend("http://127.0.0.1:8080")
        backend.camera_id = "camera-1"
        calls: list[tuple[str, str, dict[str, str]]] = []
        backend._request = lambda method, path, payload=None: calls.append((method, path, payload or {})) or {}  # type: ignore[method-assign]

        backend.action("zoom_out")

        self.assertEqual(calls, [("POST", "/api/cameras/camera-1/actions/zoom", {"direction": "out", "speed": "normal"})])


if __name__ == "__main__":
    unittest.main()
