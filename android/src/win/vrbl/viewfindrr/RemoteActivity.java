package win.vrbl.viewfindrr;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.res.ColorStateList;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Insets;
import android.graphics.Paint;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.RippleDrawable;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.text.InputFilter;
import android.text.InputType;
import android.text.method.PasswordTransformationMethod;
import android.view.Gravity;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import java.io.IOException;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Set;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONArray;
import org.json.JSONObject;

/** Touch controls for the Sony camera attached to an approved Viewfindrr desktop. */
public final class RemoteActivity extends Activity {
    private static final int SCAN_QR = 41;
    private static final long PING_DELAY_MS = 20_000;
    private static final int BG = 0xff090b10, PANEL = 0xff111620, BORDER = 0xff2a3548;
    private static final int TEXT = 0xfff3f6fb, SUBTLE = 0xffb4c0d1, BLUE = 0xff9abaff;
    private static final int PRIMARY = 0xffa3bfff, ON_PRIMARY = 0xff101d38;
    private static final int GREEN = 0xff8bd8bb, AMBER = 0xffffd695, ERROR = 0xffffb6ae;
    private static final int MATCH = LinearLayout.LayoutParams.MATCH_PARENT;
    private static final int WRAP = LinearLayout.LayoutParams.WRAP_CONTENT;
    private static final String[][] PROPERTIES = {
        {"iso", "ISO"}, {"shutter", "Shutter speed"}, {"aperture", "Aperture"},
        {"white_balance", "White balance"}, {"focus_mode", "Focus mode"}
    };

    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService worker = Executors.newSingleThreadExecutor();
    private final List<Button> controlButtons = new ArrayList<>();
    private ScrollView scroll;
    private LinearLayout content;
    private TextView feedback;
    private EditText addressInput, fingerprintInput, pinInput;
    private AlertDialog chooser;
    private RemoteClient client;
    private boolean busy;
    private boolean scanning;
    private final Runnable heartbeat = () -> dispatch(RemoteClient::ping, false, true);

    @FunctionalInterface
    private interface Command {
        void run(RemoteClient connected) throws IOException;
    }

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        getWindow().setStatusBarColor(BG);
        getWindow().setNavigationBarColor(BG);
        getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);

        scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setClipToPadding(false);
        scroll.setBackgroundColor(BG);
        scroll.setSaveEnabled(false);
        scroll.setVerticalScrollBarEnabled(false);
        if (Build.VERSION.SDK_INT >= 30) {
            getWindow().setDecorFitsSystemWindows(false);
            getWindow().setStatusBarContrastEnforced(false);
            getWindow().setNavigationBarContrastEnforced(false);
            scroll.setOnApplyWindowInsetsListener((view, windowInsets) -> {
                Insets bars = windowInsets.getInsets(WindowInsets.Type.systemBars()
                        | WindowInsets.Type.displayCutout() | WindowInsets.Type.ime());
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom);
                return WindowInsets.CONSUMED;
            });
        }
        FrameLayout center = new FrameLayout(this);
        scroll.addView(center, new ScrollView.LayoutParams(MATCH, WRAP));
        content = new LinearLayout(this) {
            @Override protected void onMeasure(int width, int height) {
                int bounded = Math.min(View.MeasureSpec.getSize(width), dp(568));
                super.onMeasure(View.MeasureSpec.makeMeasureSpec(bounded, View.MeasureSpec.EXACTLY), height);
            }
        };
        content.setOrientation(LinearLayout.VERTICAL);
        content.setPadding(dp(20), dp(22), dp(20), dp(28));
        center.addView(content, new FrameLayout.LayoutParams(MATCH, WRAP, Gravity.TOP | Gravity.CENTER_HORIZONTAL));
        setContentView(scroll);
        showPairing(null, false);
    }

    private void showPairing(String message, boolean error) {
        resetContents();
        brand("NOT CONNECTED", SUBTLE);
        heading(content, "Camera remote", 32);
        label(content, "Control the Sony connected to Viewfindrr on your Mac or Linux computer.", 16, SUBTLE, 7);
        setupCard();
        feedback = label(content, "", 15, SUBTLE, 14);
        showFeedback(message, error);
        label(content, "Private connection. No account, cloud relay, or video stream.", 13, SUBTLE, 18);
        scroll.scrollTo(0, 0);
    }

    private void setupCard() {
        LinearLayout card = card(content, 24);
        heading(card, "Pair with desktop", 20);
        label(card, "Open Phone Remote in Viewfindrr and start a session on the same Wi-Fi or a reachable private Tailscale network.", 15, SUBTLE, 6);
        Button scan = button(card, "Scan pairing QR", true, 16, ignored -> {
            clearPairingFields();
            scanning = true;
            startActivityForResult(new Intent(this, ScanActivity.class), SCAN_QR);
        });
        scan.setTooltipText("Scan the code shown on your computer");
        Button manual = button(card, "Enter pairing details manually", false, 10, null);
        LinearLayout fields = new LinearLayout(this);
        fields.setOrientation(LinearLayout.VERTICAL);
        fields.setVisibility(View.GONE);
        card.addView(fields, new LinearLayout.LayoutParams(MATCH, WRAP));
        manual.setOnClickListener(ignored -> {
            boolean opening = fields.getVisibility() != View.VISIBLE;
            fields.setVisibility(opening ? View.VISIBLE : View.GONE);
            manual.setText(opening ? "Hide manual pairing" : "Enter pairing details manually");
            if (!opening) {
                hideKeyboard();
                clearPairingFields();
            }
        });
        addressInput = field(fields, "Desktop IP address and port", "192.168.1.20:5048",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI, 48, false);
        fingerprintInput = field(fields, "Certificate fingerprint", "First 16 hex characters",
                InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS, 48, false);
        pinInput = field(fields, "Pairing PIN", "8 digits",
                InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_VARIATION_PASSWORD, 8, true);
        pinInput.setOnEditorActionListener((view, action, event) -> {
            if (action != EditorInfo.IME_ACTION_DONE) return false;
            connectManually();
            return true;
        });
        button(fields, "Connect to desktop", true, 14, ignored -> connectManually());
    }

    private EditText field(LinearLayout parent, String title, String hint, int inputType, int length, boolean done) {
        TextView name = label(parent, title, 14, TEXT, 15);
        EditText field = new EditText(this);
        field.setId(View.generateViewId());
        name.setLabelFor(field.getId());
        field.setTextColor(TEXT);
        field.setTextSize(16);
        field.setHint(hint);
        field.setHintTextColor(SUBTLE);
        field.setInputType(inputType);
        field.setSingleLine(true);
        if (done) field.setTransformationMethod(PasswordTransformationMethod.getInstance());
        field.setImeOptions((done ? EditorInfo.IME_ACTION_DONE : EditorInfo.IME_ACTION_NEXT)
                | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING | EditorInfo.IME_FLAG_NO_EXTRACT_UI);
        field.setFilters(new InputFilter[]{new InputFilter.LengthFilter(length)});
        field.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        field.setSaveEnabled(false);
        field.setBackground(box(BG, BORDER, 11));
        field.setPadding(dp(12), dp(9), dp(12), dp(9));
        field.setMinHeight(dp(52));
        add(parent, field, 5);
        return field;
    }

    private void connectManually() {
        try {
            startPairing(Pairing.manual(addressInput.getText().toString().trim(),
                    fingerprintInput.getText().toString().trim(), pinInput.getText().toString()));
        } catch (IllegalArgumentException e) {
            showFeedback("Check the address, fingerprint, and PIN shown on the desktop.", true);
            scroll.post(() -> scroll.smoothScrollTo(0, content.getBottom()));
        }
    }

    @Override protected void onActivityResult(int request, int result, Intent data) {
        super.onActivityResult(request, result, data);
        if (request != SCAN_QR) return;
        scanning = false;
        if (result == RESULT_OK && data != null) {
            String raw = data.getStringExtra("pairing");
            if (raw != null) {
                try {
                    startPairing(Pairing.parse(raw));
                    return;
                } catch (IllegalArgumentException ignored) {
                    showFeedback("That QR code is not a valid Viewfindrr pairing code.", true);
                    return;
                }
            }
        }
        if (data != null && data.hasExtra("error")) {
            showFeedback("Could not scan the code. You can enter the pairing details instead.", true);
        }
    }

    private void startPairing(Pairing pairing) {
        if (client != null) return;
        hideKeyboard();
        final RemoteClient next = new RemoteClient(pairing);
        client = next;
        busy = true;
        resetContents();
        brand("PAIRING", AMBER);
        heading(content, "Approve on desktop", 30);
        label(content, "Allow this phone in the Viewfindrr window to start controlling the camera.", 16, SUBTLE, 8);
        button(content, "Cancel pairing", false, 24, ignored -> disconnect("Pairing canceled.", false));
        scroll.scrollTo(0, 0);
        worker.execute(() -> {
            try {
                next.connect();
                JSONObject state = next.state();
                ui.post(() -> {
                    if (client != next) return;
                    busy = false;
                    showControls(state);
                    scheduleHeartbeat();
                });
            } catch (IOException e) {
                ui.post(() -> {
                    if (client == next) disconnect(message(e, "Could not pair with the desktop."), true);
                });
            }
        });
    }

    private void showControls(JSONObject state) {
        resetContents();
        brand("CONNECTED", GREEN);
        heading(content, "Camera remote", 32);
        label(content, state.optString("camera", "Connected Sony camera"), 16, SUBTLE, 7);
        feedback = label(content, "", 14, SUBTLE, 12);
        showFeedback(null, false);

        Set<String> actions = new HashSet<>();
        JSONArray advertised = state.optJSONArray("actions");
        if (advertised != null) {
            for (int i = 0; i < advertised.length(); i++) actions.add(advertised.optString(i));
        }

        if (actions.contains("zoom_in") || actions.contains("zoom_out") || actions.contains("focus")) {
            LinearLayout lens = card(content, 22);
            heading(lens, "Lens", 20);
            label(lens, "Each tap makes a short adjustment.", 14, SUBTLE, 5);
            if (actions.contains("zoom_in") || actions.contains("zoom_out")) {
                LinearLayout row = new LinearLayout(this);
                row.setOrientation(LinearLayout.HORIZONTAL);
                add(lens, row, 12);
                if (actions.contains("zoom_out")) zoomButton(row, "Zoom out", "zoom_out", false);
                if (actions.contains("zoom_in")) zoomButton(row, "Zoom in", "zoom_in", row.getChildCount() > 0);
            }
            if (actions.contains("focus")) {
                controlButtons.add(button(lens, "Autofocus", true, 10,
                        ignored -> dispatch(c -> c.action("focus"), false, false)));
            }
        }

        JSONObject offered = state.optJSONObject("settings");
        JSONObject current = state.optJSONObject("current");
        LinearLayout settings = null;
        for (String[] setting : PROPERTIES) {
            String key = setting[0];
            String title = setting[1];
            JSONArray options = offered == null ? null : offered.optJSONArray(key);
            if (options == null || options.length() == 0) continue;
            if (settings == null) {
                settings = card(content, 16);
                heading(settings, "Camera settings", 20);
            }
            String selected = current == null || current.isNull(key) ? "" : current.optString(key);
            Button change = button(settings, title + "\n" + (selected.isEmpty() ? "Choose value" : selected),
                    false, 8, ignored -> chooseValue(key, title, selected, options));
            change.setGravity(Gravity.CENTER_VERTICAL | Gravity.START);
            controlButtons.add(change);
        }
        if (controlButtons.isEmpty()) {
            label(card(content, 22), "This camera connection did not report any remote controls.", 16, SUBTLE, 0);
        }
        controlButtons.add(button(content, "Refresh camera controls", false, 16,
                ignored -> dispatch(c -> {}, true, false)));
        button(content, "Disconnect", false, 8, ignored -> disconnect("Disconnected from desktop.", false));
    }

    private void zoomButton(LinearLayout row, String name, String action, boolean second) {
        Button b = makeButton(name, false, ignored -> dispatch(c -> c.action(action), false, false));
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(0, WRAP, 1);
        if (second) params.setMarginStart(dp(10));
        row.addView(b, params);
        controlButtons.add(b);
    }

    private void chooseValue(String key, String title, String selected, JSONArray options) {
        if (busy || client == null || chooser != null) return;
        List<String> values = new ArrayList<>();
        for (int i = 0; i < options.length(); i++) {
            Object option = options.opt(i);
            if (option instanceof String && !((String) option).isEmpty()) values.add((String) option);
        }
        if (values.isEmpty()) return;
        String[] labels = values.toArray(new String[0]);
        chooser = new AlertDialog.Builder(this, android.R.style.Theme_Material_Dialog_Alert)
                .setTitle(title)
                .setSingleChoiceItems(labels, values.indexOf(selected), (dialog, which) -> {
                    dialog.dismiss();
                    dispatch(c -> c.set(key, labels[which]), true, false);
                })
                .setNegativeButton("Cancel", null)
                .create();
        chooser.setOnDismissListener(dialog -> chooser = null);
        chooser.show();
    }

    private void dispatch(Command command, boolean refresh, boolean silent) {
        final RemoteClient expected = client;
        if (expected == null || busy) return;
        // A chooser can stay open for more than 90s. Keep the session alive
        // without swallowing a tap or silently queuing another camera command.
        if (silent && chooser != null) {
            worker.execute(() -> {
                try {
                    expected.ping();
                    ui.post(() -> { if (client == expected && !busy) scheduleHeartbeat(); });
                } catch (IOException lost) {
                    ui.post(() -> {
                        if (client == expected) disconnect("Desktop disconnected. Pair again.", true);
                    });
                }
            });
            return;
        }
        ui.removeCallbacks(heartbeat);
        busy = true;
        setControlsEnabled(false);
        if (!silent) {
            showFeedback(refresh ? "Reading camera settings…" : "Sending to camera…", false);
        }
        worker.execute(() -> {
            try {
                command.run(expected);
                JSONObject state = refresh ? expected.state() : null;
                ui.post(() -> {
                    if (client != expected) return;
                    busy = false;
                    if (state != null) {
                        int oldScroll = scroll.getScrollY();
                        showControls(state);
                        scroll.post(() -> { if (client == expected) scroll.scrollTo(0, oldScroll); });
                    }
                    setControlsEnabled(true);
                    if (!silent) showFeedback(refresh ? "Controls updated." : "Camera command sent.", false);
                    scheduleHeartbeat();
                });
            } catch (IOException e) {
                boolean alive = false;
                if (!silent) {
                    try {
                        expected.ping();
                        alive = true;
                    } catch (IOException ignored) {
                        // The session cannot be used again; discard it and require a fresh PIN.
                    }
                }
                final boolean stillPaired = alive;
                ui.post(() -> {
                    if (client != expected) return;
                    if (!stillPaired) {
                        disconnect("The desktop connection ended. Start a new session to reconnect.", true);
                        return;
                    }
                    busy = false;
                    setControlsEnabled(true);
                    showFeedback(message(e, "The camera did not accept the command."), true);
                    scheduleHeartbeat();
                });
            }
        });
    }

    private void setControlsEnabled(boolean enabled) {
        for (Button b : controlButtons) {
            b.setEnabled(enabled);
            b.setAlpha(enabled ? 1f : .55f);
        }
    }

    private void scheduleHeartbeat() {
        ui.removeCallbacks(heartbeat);
        if (client != null) ui.postDelayed(heartbeat, PING_DELAY_MS);
    }

    private void disconnect(String why, boolean error) {
        releaseSession();
        showPairing(why, error);
    }

    private void releaseSession() {
        RemoteClient old = client;
        client = null;
        busy = false;
        ui.removeCallbacks(heartbeat);
        if (chooser != null) chooser.dismiss();
        clearPairingFields();
        if (old != null) old.close();
    }

    @Override protected void onStop() {
        super.onStop();
        if (!scanning) {
            if (client != null) disconnect("Session ended when the app left the foreground.", false);
            else clearPairingFields();
        }
    }

    @Override protected void onDestroy() {
        releaseSession();
        ui.removeCallbacksAndMessages(null);
        worker.shutdownNow();
        super.onDestroy();
    }

    private void clearPairingFields() {
        if (addressInput != null) addressInput.getText().clear();
        if (fingerprintInput != null) fingerprintInput.getText().clear();
        if (pinInput != null) pinInput.getText().clear();
    }

    private void resetContents() {
        clearPairingFields();
        addressInput = null;
        fingerprintInput = null;
        pinInput = null;
        feedback = null;
        controlButtons.clear();
        content.removeAllViews();
    }

    private void hideKeyboard() {
        View view = getCurrentFocus();
        if (view != null) {
            InputMethodManager ime = getSystemService(InputMethodManager.class);
            if (ime != null) ime.hideSoftInputFromWindow(view.getWindowToken(), 0);
            view.clearFocus();
        }
    }

    private void showFeedback(String message, boolean error) {
        if (feedback == null) return;
        feedback.setVisibility(message == null ? View.GONE : View.VISIBLE);
        feedback.setTextColor(error ? ERROR : SUBTLE);
        feedback.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        feedback.setText(message);
    }

    private static String message(IOException error, String fallback) {
        String safe = error.getMessage();
        return safe == null || safe.isEmpty() ? fallback : safe;
    }

    private void brand(String status, int tint) {
        LinearLayout row = new LinearLayout(this);
        row.setOrientation(LinearLayout.HORIZONTAL);
        row.setGravity(Gravity.CENTER_VERTICAL);
        add(content, row, 0);
        View mark = new Reticle();
        mark.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        row.addView(mark, new LinearLayout.LayoutParams(dp(38), dp(38)));
        LinearLayout column = new LinearLayout(this);
        column.setOrientation(LinearLayout.VERTICAL);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(MATCH, WRAP);
        params.setMarginStart(dp(10));
        row.addView(column, params);
        TextView word = label(column, "VIEWFINDRR / REMOTE", 13, BLUE, 0);
        word.setTypeface(Typeface.create("monospace", Typeface.BOLD));
        word.setLetterSpacing(.06f);
        TextView connection = label(column, status, 12, tint, 3);
        connection.setTypeface(Typeface.create("monospace", Typeface.BOLD));
        connection.setLetterSpacing(.04f);
        View line = new View(this);
        line.setBackgroundColor(BORDER);
        LinearLayout.LayoutParams divider = new LinearLayout.LayoutParams(MATCH, dp(1));
        divider.setMargins(0, dp(17), 0, dp(14));
        content.addView(line, divider);
    }

    private final class Reticle extends View {
        private final Paint paint = new Paint(Paint.ANTI_ALIAS_FLAG);

        Reticle() { super(RemoteActivity.this); }

        @Override protected void onDraw(Canvas canvas) {
            super.onDraw(canvas);
            canvas.save();
            canvas.scale(getWidth() / 38f, getHeight() / 38f);
            paint.setColor(PANEL);
            canvas.drawRoundRect(0, 0, 38, 38, 9, 9, paint);
            paint.setColor(TEXT);
            paint.setStrokeWidth(1.75f);
            canvas.drawLines(new float[]{8,15,8,8, 8,8,15,8, 23,8,30,8, 30,8,30,15,
                    8,23,8,30, 8,30,15,30, 23,30,30,30, 30,30,30,23}, paint);
            paint.setColor(BLUE);
            canvas.drawLines(new float[]{14,19,17,19, 21,19,24,19, 19,14,19,17, 19,21,19,24}, paint);
            canvas.restore();
        }
    }

    private LinearLayout card(LinearLayout parent, int top) {
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setBackground(box(PANEL, BORDER, 17));
        card.setPadding(dp(15), dp(16), dp(15), dp(16));
        add(parent, card, top);
        return card;
    }

    private void heading(LinearLayout parent, String text, int size) {
        TextView heading = label(parent, text, size, TEXT, 0);
        heading.setTypeface(Typeface.create("sans-serif", Typeface.BOLD));
        if (Build.VERSION.SDK_INT >= 28) heading.setAccessibilityHeading(true);
    }

    private TextView label(LinearLayout parent, String text, int size, int color, int top) {
        TextView label = new TextView(this);
        label.setText(text);
        label.setTextSize(size);
        label.setTextColor(color);
        label.setLineSpacing(dp(2), 1f);
        add(parent, label, top);
        return label;
    }

    private Button button(LinearLayout parent, String text, boolean primary, int top, View.OnClickListener click) {
        Button b = makeButton(text, primary, click);
        add(parent, b, top);
        return b;
    }

    private Button makeButton(String text, boolean primary, View.OnClickListener click) {
        Button button = new Button(this);
        button.setAllCaps(false);
        button.setText(text);
        button.setTextSize(16);
        button.setTextColor(primary ? ON_PRIMARY : TEXT);
        button.setTypeface(Typeface.create("sans-serif-medium", Typeface.NORMAL));
        button.setMinimumHeight(dp(52));
        button.setMinHeight(dp(52));
        button.setMinWidth(0);
        button.setMinimumWidth(0);
        button.setPadding(dp(12), dp(10), dp(12), dp(10));
        button.setStateListAnimator(null);
        GradientDrawable fill = box(primary ? PRIMARY : BG, primary ? PRIMARY : BORDER, 11);
        button.setBackground(new RippleDrawable(ColorStateList.valueOf(primary ? 0x32101d38 : 0x38aec7ff),
                fill, box(Color.WHITE, Color.WHITE, 11)));
        if (click != null) button.setOnClickListener(click);
        return button;
    }

    private GradientDrawable box(int color, int stroke, int radius) {
        GradientDrawable bg = new GradientDrawable();
        bg.setColor(color);
        bg.setCornerRadius(dp(radius));
        bg.setStroke(dp(1), stroke);
        return bg;
    }

    private void add(LinearLayout parent, View child, int top) {
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(MATCH, WRAP);
        params.topMargin = dp(top);
        parent.addView(child, params);
    }

    private int dp(float units) {
        return Math.round(units * getResources().getDisplayMetrics().density);
    }
}
