# Viewfindrr Remote for Android

Control the Sony camera connected to your Linux or macOS computer. Keep the live
picture on the desktop. The Android app only receives camera menus, current
settings when available and command results. It does not request microphone,
location, storage or account access.

## Pair in about a minute

1. Install or update **desktop** Viewfindrr from the same revision as this
   companion. For a checkout, run `./scripts/bootstrap.sh`, then `make run`.
   Connect the Sony in the camera controls, not just an HDMI capture card.
2. Install the signed `Viewfindrr-Remote.apk` on Android 8.0 or newer. Verify
   its SHA-256 against the one provided with your build. If Android asks,
   allow your file manager to install this app, then turn that permission off.
3. Put both devices on the same trusted Wi-Fi network. For an existing
   **Tailscale** connection, instead bring both devices online in the same
   tailnet and confirm the phone can access the desktop using its private IPv4
   address. No Tailscale account is needed for ordinary LAN use.
4. On the desktop select **Phone remote → your interface → Start pairing**.
   Pick the Wi-Fi/Ethernet address for LAN use; for Tailscale pick its actual
   interface and 100.x address. The tunnel label is an address-range hint, not
   proof a network is Tailscale. The app never changes routes or firewall rules.
5. In **Viewfindrr Remote**, choose **Scan pairing QR**. The phone camera is
   used only to read this code locally. Alternatively, choose **Enter pairing
   details manually** and enter the desktop's `IP:port`, 16 hex characters and
   eight-digit PIN. Copy leading zeros. A new code is generated every time.
6. Confirm the phone's address on the computer and click **Approve this phone**
   within 45 seconds. Never approve a prompt that you did not initiate.
   **Hide** keeps the session active. The top bar shows the connection status.
7. Use the zoom and autofocus buttons or tap a setting to choose a value.
   **Refresh camera controls** re-reads the camera. Disconnect from the phone
   or choose **Turn off / revoke** on the desktop. Leaving the phone app ends
   the session. Start pairing again to reconnect.

## Camera support

| Connection to desktop | Controls, only where the camera reports support |
| --- | --- |
| gphoto2 USB | Writable range zoom, one-shot autofocus, ISO, shutter, aperture, focus mode and white balance |
| Legacy Sony Camera Remote API | Single-step zoom, brief autofocus with automatic release, and advertised ISO, shutter, aperture and focus-mode menus |
| Sony SDK server, video-only input, file or webcam | No phone control. These do not expose the required capability data here. |

**Autofocus** is a request, not proof of focus. There is no manual focus-distance
slider or tap-to-focus point selection. Zoom needs a controllable lens/camera.
If focus release cannot be confirmed, the desktop ends the session and asks
you to check the camera. A command already delivered to the camera cannot be
undone by revoking access. Recording, capture, file transfer, live video and
general desktop control are excluded.

If the phone cannot connect, check that the QR code has not expired, both
clocks are correct and your private network allows device-to-device TCP on the
displayed port. Guest Wi-Fi may isolate clients. A computer joined directly to
a camera's Wi-Fi may need another link (such as Ethernet) to reach your phone.
Use a new pairing code after changing networks. Do not forward a public port.
Bluetooth is not implemented.

## Build and verify

From the repository root, install JDK 17 or 21, Python 3.11+, Android SDK
platform 35 and build tools 35.0.0, Bash, curl, shasum and zip. Use macOS or
Linux. The scripts never install a device driver or modify desktop services.

```sh
export ANDROID_HOME=/path/to/your/android-sdk
./scripts/bootstrap.sh
QT_QPA_PLATFORM=offscreen make check
./android/build.sh --test
```

The output is `android/build/Viewfindrr-Remote.apk`. The script checks SHA-256
before using downloaded jars, compiles, aligns, signs and verifies the APK and
prints its package, permissions, signer certificate and SHA-256. To build just
the APK, omit `--test`. The default compiler is javac; a local trusted Eclipse
compiler jar can be supplied via `ECJ_JAR`. For a nonstandard SDK, set
`BUILD_TOOLS` to its tools directory and `PLATFORM_JAR` to its android.jar.

The first build creates a **local sideload** key under
`~/.local/share/viewfindrr-remote-local-signing`. Keep this directory private
and outside the checkout. Future updates have to use the same signing key;
otherwise uninstall the previous copy first. This is not a Play Store release.

The desktop test suite exercises camera capabilities and the TLS listener.
`--test` additionally decodes actual Qt QR pixels with the Java code used by
the APK and checks both pairing routes over a real TLS loopback connection.
Camera JSON-RPC and the approval click are simulated. A passing test does not
verify a physical Android camera, real Sony hardware, Wi-Fi, Tailscale or macOS.
For field testing, check unsupported controls stay absent, try both zoom
directions and autofocus, confirm a menu change on the camera, and verify
desktop revocation blocks the next phone command.

## Protocol and dependencies

The desktop starts no listener until requested. It binds one selected private
IPv4 address (RFC 1918 or 100.64.0.0/10) on an ephemeral TCP port. Server and
client use TLS 1.2 or newer. The QR contains the endpoint, full SHA-256 digest
of a fresh self-signed certificate and an eight-digit random PIN. Manual entry
uses its first 64 bits instead; prefer QR when possible. The app pins the
certificate before sending the PIN. Treat the QR code as private. It expires
after three minutes or five incorrect codes. A matching PIN closes the
listener; only a desktop-approved connection can proceed. Heartbeats check
the session, not the camera. A silent connection expires after 90 seconds.
No pairing record is retained. The desktop temporarily loads its session key
from a private temporary directory. This protects the phone-to-desktop leg;
the desktop-to-camera connection uses its existing transport.

The versioned `vfr1` invitation is decoded in the app, not by a web service.
The connection carries one bounded UTF-8 JSON request and reply per line.
Only pair, ping, read state, named lens actions and whitelisted camera settings
can be sent. Arbitrary camera methods, paths and executable commands are not
part of the protocol.

* The APK bundles [ZXing Core 3.5.3](https://github.com/zxing/zxing/tree/zxing-3.5.3)
  unchanged as a Java dependency. Its [license and notices](assets/ZXING-LICENSE.txt)
  are packaged with the app. The icon adapts Viewfindrr's existing SVG.
* The desktop uses [python-qrcode](https://github.com/lincolnloop/python-qrcode)
  (BSD with upstream MIT notices) and [cryptography](https://cryptography.io/)
  (Apache-2.0 or BSD-3-Clause). Tested with 8.2 and 51.0.1 respectively;
  desktop dependency ranges follow the existing Python project conventions.
* The JVM test harness uses [JSON-java 20250107](https://github.com/stleary/JSON-java/tree/20250107)
  (public domain). Android supplies its own JSON implementation; the fixture
  jar is never bundled. No Sony SDK binaries are included.
