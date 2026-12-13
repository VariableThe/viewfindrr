package win.vrbl.viewfindrr;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.ImageFormat;
import android.hardware.Camera;
import android.os.Bundle;
import android.view.Gravity;
import android.view.SurfaceHolder;
import android.view.SurfaceView;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.IOException;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** One-shot offline QR scan. The camera is never opened in manual mode. */
@SuppressWarnings("deprecation")
public final class ScanActivity extends Activity implements SurfaceHolder.Callback {
    private final ExecutorService decoder = Executors.newSingleThreadExecutor();
    private SurfaceHolder holder;
    private Camera camera;
    private boolean resumed;

    @Override protected void onCreate(Bundle state) {
        super.onCreate(state);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        LinearLayout panel = new LinearLayout(this);
        panel.setOrientation(LinearLayout.VERTICAL);
        panel.setBackgroundColor(0xff0b0d12);
        int margin = (int) (getResources().getDisplayMetrics().density * 22);
        panel.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(margin + insets.getSystemWindowInsetLeft(),
                margin + insets.getSystemWindowInsetTop(), margin + insets.getSystemWindowInsetRight(),
                margin + insets.getSystemWindowInsetBottom());
            return insets;
        });
        TextView title = new TextView(this);
        title.setText("Scan the QR on your own Viewfindrr desktop");
        title.setTextSize(21);
        title.setTextColor(0xfff3f6ff);
        title.setGravity(Gravity.CENTER);
        title.setPadding(0, 0, 0, margin);
        panel.addView(title, new LinearLayout.LayoutParams(-1, -2));
        SurfaceView preview = new SurfaceView(this);
        preview.getHolder().addCallback(this);
        panel.addView(preview, new LinearLayout.LayoutParams(-1, 0, 1));
        Button back = new Button(this);
        back.setText("Enter code instead");
        back.setOnClickListener(v -> finish());
        panel.addView(back, new LinearLayout.LayoutParams(-1, -2));
        setContentView(panel);
        if (!granted()) requestPermissions(new String[]{Manifest.permission.CAMERA}, 1);
    }

    private boolean granted() {
        return checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED;
    }

    @Override public void onRequestPermissionsResult(int request, String[] permissions, int[] results) {
        super.onRequestPermissionsResult(request, permissions, results);
        if (granted()) startCamera();
        else failed("Camera permission not granted. Enter the code instead.");
    }

    @Override protected void onResume() { super.onResume(); resumed = true; startCamera(); }
    @Override protected void onPause() { resumed = false; release(); super.onPause(); }
    @Override protected void onDestroy() { decoder.shutdownNow(); super.onDestroy(); }
    @Override public void surfaceCreated(SurfaceHolder s) { holder = s; startCamera(); }
    @Override public void surfaceChanged(SurfaceHolder s, int format, int width, int height) {}
    @Override public void surfaceDestroyed(SurfaceHolder s) { holder = null; release(); }

    private void startCamera() {
        if (!resumed || isFinishing() || holder == null || camera != null || !granted()) return;
        try {
            Camera.CameraInfo info = new Camera.CameraInfo();
            int id = 0;
            for (; id < Camera.getNumberOfCameras(); id++) {
                Camera.getCameraInfo(id, info);
                if (info.facing == Camera.CameraInfo.CAMERA_FACING_BACK) break;
            }
            if (id >= Camera.getNumberOfCameras()) {
                failed("No rear camera. Enter the code instead.");
                return;
            }
            camera = Camera.open(id);
            Camera.Parameters p = camera.getParameters();
            p.setPreviewFormat(ImageFormat.NV21);
            Camera.Size chosen = null;
            for (Camera.Size size : p.getSupportedPreviewSizes()) {
                if (chosen == null || Math.abs(size.width - 1280) < Math.abs(chosen.width - 1280))
                    chosen = size;
            }
            if (chosen != null) p.setPreviewSize(chosen.width, chosen.height);
            List<String> modes = p.getSupportedFocusModes();
            if (modes != null && modes.contains(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE))
                p.setFocusMode(Camera.Parameters.FOCUS_MODE_CONTINUOUS_PICTURE);
            camera.setParameters(p);
            int rotation = getWindowManager().getDefaultDisplay().getRotation() * 90;
            camera.setDisplayOrientation((info.orientation - rotation + 360) % 360);
            camera.setPreviewDisplay(holder);
            camera.startPreview();
            frame(camera);
        } catch (RuntimeException | IOException e) {
            failed("Camera unavailable. Enter the code instead.");
        }
    }

    private void frame(Camera device) {
        if (device != camera || isFinishing()) return;
        try {
            Camera.Size size = device.getParameters().getPreviewSize();
            device.setOneShotPreviewCallback((bytes, source) -> {
                if (source != camera || decoder.isShutdown()) return;
                decoder.execute(() -> {
                    String invitation = QrDecoder.decode(bytes, size.width, size.height);
                    runOnUiThread(() -> {
                        if (source != camera || isFinishing()) return;
                        if (invitation == null) {
                            getWindow().getDecorView().postDelayed(() -> frame(source), 90);
                            return;
                        }
                        setResult(RESULT_OK, new Intent().putExtra("pairing", invitation));
                        finish();
                    });
                });
            });
        } catch (RuntimeException e) {
            failed("Could not scan. Enter the code instead.");
        }
    }

    private void failed(String reason) {
        setResult(RESULT_CANCELED, new Intent().putExtra("error", reason));
        finish();
    }

    private void release() {
        if (camera == null) return;
        Camera old = camera;
        camera = null;
        old.release();
    }
}
