package com.walkmap.app;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.opengl.GLSurfaceView;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.os.SystemClock;
import android.text.InputType;
import android.text.method.PasswordTransformationMethod;
import android.view.View;
import android.view.WindowManager;
import android.widget.ArrayAdapter;
import android.widget.AdapterView;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.Spinner;
import android.widget.TextView;

import com.google.ar.core.ArCoreApk;
import com.google.ar.core.Config;
import com.google.ar.core.Session;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

import java.net.URI;
import java.net.URL;

public final class MainActivity extends Activity {
    private static final String USB_URL = "http://127.0.0.1:8765";
    private static final int WIFI_PERMISSION = 101;
    private static final int CAMERA_PERMISSION = 102;
    // One process-wide uploader keeps an Activity recreation from starting overlapping captures.
    private static Upload activeUpload;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private EditText endpointField;
    private EditText tokenField;
    private CheckBox trustedLan;
    private CheckBox recordCamera;
    private Spinner mode;
    private Button connect;
    private Button start;
    private Button stop;
    private Button discard;
    private Button wifiPermission;
    private TextView connection;
    private TextView capabilities;
    private TextView status;
    private LinearLayout preview;
    private SharedPreferences preferences;
    private Upload upload;
    private Radio radio;
    private Session arSession;
    private GLSurfaceView cameraView;
    private VisualCapture visual;
    private boolean capturing;
    private boolean foreground;
    private boolean installRequested;
    private boolean arResumed;
    private boolean connectPending;
    private long previousScanRequestMs = -35_000;
    private String event = "Ready";
    private String interruption = "";
    private String finalVisualStatus = "";

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);
        preferences = getSharedPreferences("capture", MODE_PRIVATE);
        upload = activeUpload;
        if (upload == null && preferences.contains("pending_capture")) {
            interruption = "A previous capture ended without confirmed finish. Unsaved phone data may be lost.";
        }

        ScrollView scroll = new ScrollView(this);
        LinearLayout body = new LinearLayout(this);
        body.setOrientation(LinearLayout.VERTICAL);
        body.setPadding(dp(20), dp(16), dp(20), dp(20));
        body.setFocusableInTouchMode(true);
        scroll.addView(body);
        setContentView(scroll);
        body.requestFocus();

        TextView title = label(body, "WalkMap");
        title.setTextSize(26);
        label(body, "USB: adb reverse tcp:8765 tcp:8765");
        label(body, "Receiver URL");
        endpointField = field(body, USB_URL, InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        endpointField.setContentDescription("Receiver URL");
        label(body, "Receiver token");
        tokenField = field(body, "", InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        tokenField.setTransformationMethod(PasswordTransformationMethod.getInstance());
        tokenField.setContentDescription("Receiver token");
        tokenField.setSaveEnabled(false);
        if ((getApplicationInfo().flags & android.content.pm.ApplicationInfo.FLAG_DEBUGGABLE) != 0) {
            String endpoint = getIntent().getStringExtra("server_url");
            String token = getIntent().getStringExtra("auth_token");
            if (endpoint != null) {
                endpointField.setText(endpoint);
            }
            if (token != null) {
                tokenField.setText(token);
            }
            getIntent().removeExtra("auth_token");
        }
        trustedLan = new CheckBox(this);
        trustedLan.setText("Allow cleartext on trusted LAN");
        body.addView(trustedLan);
        connect = button(body, "Check receiver", this::checkReceiver);
        connection = label(body, "Receiver connection unchecked");

        label(body, "Capture source");
        mode = new Spinner(this);
        mode.setAdapter(new ArrayAdapter<>(this, android.R.layout.simple_spinner_dropdown_item,
                new String[]{"Radio survey · camera off", "Visual SLAM · camera on"}));
        body.addView(mode);
        recordCamera = new CheckBox(this);
        recordCamera.setText("Record camera snapshots · target 5 fps · no audio");
        recordCamera.setChecked(true);
        body.addView(recordCamera);
        mode.setOnItemSelectedListener(new AdapterView.OnItemSelectedListener() {
            @Override
            public void onItemSelected(AdapterView<?> parent, View view, int position, long id) {
                refresh();
            }

            @Override
            public void onNothingSelected(AdapterView<?> parent) {}
        });
        wifiPermission = button(body, "Allow Wi-Fi observations", this::askWifiPermission);
        label(body, "Wi-Fi identifiers are hashed with a fresh salt for each session.");
        capabilities = label(body, "");
        preview = new LinearLayout(this);
        body.addView(preview);
        preview.setVisibility(View.GONE);
        LinearLayout controls = new LinearLayout(this);
        body.addView(controls);
        start = button(controls, "Start capture", this::startCapture);
        stop = button(controls, "Stop capture", () -> stopCapture("Capture stopped. Waiting for receiver finish."));
        discard = button(body, "Discard pending upload", this::confirmDiscard);
        status = label(body, "");
        refresh();
    }

    @Override
    protected void onResume() {
        super.onResume();
        foreground = true;
        refreshCapabilities();
        handler.post(tick);
        handler.post(framePump);
    }

    @Override
    protected void onPause() {
        foreground = false;
        getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        handler.removeCallbacks(tick);
        handler.removeCallbacks(framePump);
        if (capturing) {
            stopCapture("Capture ended when the app left the foreground. Waiting for receiver finish.");
        }
        super.onPause();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        refreshCapabilities();
        if (requestCode == CAMERA_PERMISSION) {
            event = checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
                    ? "Camera permission granted. Press Start capture." : "Camera permission denied. Radio survey is available.";
            refresh();
        }
    }

    private final Runnable tick = new Runnable() {
        @Override
        public void run() {
            if (!foreground) {
                return;
            }
            if (capturing) {
                if (upload.failed()) {
                    stopCapture("Capture ended after an upload error.");
                } else if (visual != null && visual.failed) {
                    stopCapture(visual.status);
                } else {
                    radio.tick();
                    flush();
                }
            }
            refresh();
            handler.postDelayed(this, 1000);
        }
    };

    private final Runnable framePump = new Runnable() {
        @Override
        public void run() {
            if (!foreground) {
                return;
            }
            if (capturing && visual != null && visual.hasPacket()) {
                flush();
            }
            handler.postDelayed(this, 100);
        }
    };

    private void checkReceiver() {
        final URL endpoint;
        try {
            endpoint = readEndpoint();
        } catch (Exception e) {
            connection.setText("Enter an HTTP receiver URL and enable trusted LAN for a non-USB host.");
            return;
        }
        connectPending = true;
        connection.setText("Checking receiver...");
        refresh();
        new Thread(() -> {
            String result;
            try {
                Upload.health(endpoint);
                result = "Receiver reachable at " + endpoint;
            } catch (Exception e) {
                result = "Receiver unreachable (" + e.getClass().getSimpleName() + ")";
            }
            String message = result;
            runOnUiThread(() -> {
                connectPending = false;
                connection.setText(message);
                refresh();
            });
        }, "walkmap-health").start();
    }

    private URL readEndpoint() throws Exception {
        URI value = new URI(endpointField.getText().toString().trim());
        String path = value.getRawPath();
        String host = value.getHost();
        if (!"http".equals(value.getScheme()) || host == null || value.getUserInfo() != null
                || value.getRawQuery() != null || value.getRawFragment() != null
                || (path != null && !path.isEmpty() && !"/".equals(path))
                || value.getPort() > 65535 || value.getPort() == 0
                || (!"127.0.0.1".equals(host) && !trustedLan.isChecked())) {
            throw new IllegalArgumentException("Invalid receiver URL");
        }
        return value.toURL();
    }

    private void askWifiPermission() {
        requestPermissions(new String[]{Manifest.permission.ACCESS_FINE_LOCATION,
                Manifest.permission.ACCESS_COARSE_LOCATION}, WIFI_PERMISSION);
    }

    private void startCapture() {
        if (!foreground || capturing || (activeUpload != null && !activeUpload.canReplace())) {
            return;
        }
        final URL endpoint;
        try {
            endpoint = readEndpoint();
        } catch (Exception e) {
            event = "Enter a valid receiver URL. Enable trusted LAN explicitly for a non-USB host.";
            refresh();
            return;
        }

        String token = tokenField.getText().toString().trim();
        if (token.isEmpty() || token.indexOf('\r') >= 0 || token.indexOf('\n') >= 0) {
            event = "Enter a receiver token.";
            refresh();
            return;
        }
        boolean visualMode = mode.getSelectedItemPosition() == 1;
        boolean recording = visualMode && recordCamera.isChecked();
        if (visualMode && !prepareVisual(recording)) {
            refresh();
            return;
        }
        radio = new Radio(this, previousScanRequestMs);
        JSONObject manifest = radio.capabilities();
        put(manifest, "capture_mode", visualMode ? "visual_slam" : "radio_survey");
        if (visualMode) {
            put(manifest, "arcore_depth", depthAvailable ? "supported" : "unavailable");
            put(manifest, "camera_recording", recording);
        }
        try {
            upload = new Upload(endpoint, token, manifest, preferences);
            activeUpload = upload;
        } catch (JSONException e) {
            releaseVisual();
            event = "Unable to encode the capability manifest.";
            refresh();
            return;
        }
        event = "Capturing in foreground";
        finalVisualStatus = "";
        capturing = true;
        radio.start();
        if (cameraView != null) {
            preview.setVisibility(View.VISIBLE);
            cameraView.onResume();
        }
        refresh();
    }

    private boolean depthAvailable;

    @SuppressWarnings("deprecation")
    private boolean prepareVisual(boolean recording) {
        if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA_PERMISSION);
            return false;
        }
        try {
            ArCoreApk.InstallStatus state = ArCoreApk.getInstance().requestInstall(this, !installRequested);
            if (state == ArCoreApk.InstallStatus.INSTALL_REQUESTED) {
                installRequested = true;
                event = "Complete the ARCore installation, then press Start capture.";
                return false;
            }
            arSession = new Session(this);
            Config config = arSession.getConfig();
            depthAvailable = arSession.isDepthModeSupported(Config.DepthMode.AUTOMATIC);
            if (depthAvailable) {
                config.setDepthMode(Config.DepthMode.AUTOMATIC);
            }
            arSession.configure(config);
            arSession.resume();
            arResumed = true;

            visual = new VisualCapture(arSession, depthAvailable,
                    getWindowManager().getDefaultDisplay().getRotation(), recording);
            cameraView = new GLSurfaceView(this);
            cameraView.setEGLContextClientVersion(2);
            cameraView.setRenderer(visual);
            preview.addView(cameraView, new LinearLayout.LayoutParams(-1, dp(220)));
            return true;
        } catch (Exception e) {
            releaseVisual();
            event = "Visual capture unavailable (" + e.getClass().getSimpleName() + "). Radio survey is available.";
            return false;
        }
    }

    private void stopCapture(String reason) {
        if (!capturing) {
            return;
        }
        capturing = false;
        radio.stop();
        previousScanRequestMs = radio.lastScanRequestMs();
        if (cameraView != null) {
            cameraView.onPause();
        }
        flush();
        event = reason;
        if (visual != null) {
            visual.finishRecording(() -> handler.post(this::finishCapture));
        } else {
            finishCapture();
        }
        refresh();
    }

    private void finishCapture() {
        if (visual != null) {
            while (visual.hasPacket()) {
                flush();
            }
            finalVisualStatus = visual.displayStatus();
        }
        releaseVisual();
        upload.stop();
        refresh();
    }

    private void confirmDiscard() {
        Upload current = upload;
        if (capturing || current == null || !current.canDiscard()) {
            return;
        }
        int count = current.pending();
        new AlertDialog.Builder(this)
                .setTitle("Discard pending upload?")
                .setMessage(count + " packets are awaiting acknowledgment. Discarding clears any still pending "
                        + "packets from this phone. The receiver may retain a partial capture.")
                .setNegativeButton("Keep upload", null)
                .setPositiveButton("Discard upload", (dialog, which) -> {
                    current.discard();
                    event = "Upload discard requested";
                    refresh();
                })
                .show();
    }

    private void releaseVisual() {
        if (cameraView != null) {
            preview.removeView(cameraView);
            cameraView = null;
        }
        preview.setVisibility(View.GONE);
        if (arSession != null) {
            if (visual != null) {
                visual.detachOrigin();
            }
            if (arResumed) {
                arSession.pause();
                arResumed = false;
            }
            arSession.close();
            arSession = null;
        }
        visual = null;
    }

    private void flush() {
        JSONObject payload = visual == null ? null : visual.take();
        JSONArray sensors = radio.drainSensors();
        JSONArray wifi = radio.drainWifi();
        if (payload == null) {
            if (sensors.length() == 0 && wifi.length() == 0) {
                return;
            }
            payload = new JSONObject();
            put(payload, "source", "sensor_only");
            put(payload, "tracking", "NOT_AVAILABLE");
            put(payload, "points", new JSONArray());
        }
        put(payload, "sensors", sensors);
        put(payload, "wifi", wifi);
        put(payload, "timestamp_ns", SystemClock.elapsedRealtimeNanos());
        try {
            if (!upload.offer(payload) && visual != null) {
                visual.packetDropped(payload);
            }
        } catch (JSONException e) {
            throw new IllegalStateException(e);
        }
    }

    private void refreshCapabilities() {
        JSONObject device = new Radio(this, previousScanRequestMs).capabilities();
        capabilities.setText("Accelerometer " + device.optString("accelerometer")
                + " · gyro " + device.optString("gyroscope")
                + " · magnetometer " + device.optString("magnetometer")
                + "\nWi-Fi scan " + device.optString("wifi_scan")
                + " · RTT " + device.optString("wifi_rtt")
                + " · UWB " + device.optString("uwb")
                + " · BLE " + device.optString("bluetooth_le")
                + "\nRTT, UWB and BLE capabilities are reported without measurements.");
    }

    private void refresh() {
        int keepScreenOn = WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON;
        int captureScreenFlag = foreground && capturing ? keepScreenOn : 0;
        if ((getWindow().getAttributes().flags & keepScreenOn) != captureScreenFlag) {
            getWindow().setFlags(captureScreenFlag, keepScreenOn);
        }
        boolean locked = capturing || (activeUpload != null && !activeUpload.canReplace());
        start.setEnabled(!locked);
        stop.setEnabled(capturing);
        discard.setVisibility(!capturing && upload != null && upload.canDiscard() ? View.VISIBLE : View.GONE);
        mode.setEnabled(!locked);
        recordCamera.setVisibility(mode.getSelectedItemPosition() == 1 ? View.VISIBLE : View.GONE);
        recordCamera.setEnabled(!locked);
        endpointField.setEnabled(!locked);
        tokenField.setEnabled(!locked);
        trustedLan.setEnabled(!locked);
        connect.setEnabled(!locked && !connectPending);
        wifiPermission.setEnabled(!locked
                && checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION) != PackageManager.PERMISSION_GRANTED);
        String captureStatus = upload != null && upload.done() ? "Capture finished" : event;
        status.setText(captureStatus
                + (upload == null ? "" : "\n" + upload.status())
                + (radio == null ? "" : "\n" + radio.status())
                + (visual != null ? "\n" + visual.displayStatus()
                : finalVisualStatus.isEmpty() ? "" : "\n" + finalVisualStatus)
                + (interruption.isEmpty() ? "" : "\n" + interruption));
    }

    private TextView label(LinearLayout parent, String text) {
        TextView view = new TextView(this);
        view.setText(text);
        view.setPadding(0, dp(4), 0, dp(4));
        parent.addView(view);
        return view;
    }

    private EditText field(LinearLayout parent, String text, int inputType) {
        EditText field = new EditText(this);
        field.setText(text);
        field.setInputType(inputType);
        field.setSingleLine(true);
        parent.addView(field, new LinearLayout.LayoutParams(-1, -2));
        return field;
    }

    private Button button(LinearLayout parent, String text, Runnable action) {
        Button button = new Button(this);
        button.setText(text);
        button.setOnClickListener(view -> action.run());
        parent.addView(button);
        return button;
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    static void put(JSONObject object, String key, Object value) {
        try {
            object.put(key, value);
        } catch (JSONException e) {
            throw new IllegalArgumentException(e);
        }
    }

    static void add(JSONArray array, float value) {
        try {
            array.put((double) value);
        } catch (JSONException e) {
            throw new IllegalArgumentException(e);
        }
    }
}
