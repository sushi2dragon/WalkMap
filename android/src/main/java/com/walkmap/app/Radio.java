package com.walkmap.app;

import android.Manifest;
import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.hardware.Sensor;
import android.hardware.SensorEvent;
import android.hardware.SensorEventListener;
import android.hardware.SensorManager;
import android.location.LocationManager;
import android.net.wifi.ScanResult;
import android.net.wifi.WifiManager;
import android.os.Build;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Locale;

final class Radio implements SensorEventListener {
    private static final int[] TYPES = {
        Sensor.TYPE_ACCELEROMETER, Sensor.TYPE_GYROSCOPE, Sensor.TYPE_MAGNETIC_FIELD
    };
    private static final String[] NAMES = {"accelerometer", "gyroscope", "magnetometer"};
    private static final int MAX_SENSORS = 400;
    private static final long SCAN_INTERVAL_MS = 35_000;

    private final Activity activity;
    private final SensorManager sensors;
    private final WifiManager wifi;
    private final byte[] salt = new byte[32];
    private final MessageDigest hash;
    private JSONArray batch = new JSONArray();
    private JSONArray wifiBatch = new JSONArray();
    private boolean active;
    private boolean receiverRegistered;
    private long scans;
    private long wifiObservations;
    private long newestObservationMs = -1;
    private long lastObservationUs = -1;
    private long lastScanRequestMs = -SCAN_INTERVAL_MS;
    private long sensorDrops;
    private long wifiDrops;
    private String wifiStatus = "Waiting for capture";

    Radio(Activity activity, long previousScanRequestMs) {
        this.activity = activity;
        lastScanRequestMs = previousScanRequestMs;
        sensors = activity.getSystemService(SensorManager.class);
        wifi = activity.getApplicationContext().getSystemService(WifiManager.class);
        new SecureRandom().nextBytes(salt);
        try {
            hash = MessageDigest.getInstance("SHA-256");
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    JSONObject capabilities() {
        PackageManager manager = activity.getPackageManager();
        JSONObject manifest = new JSONObject();
        MainActivity.put(manifest, "manufacturer", Build.MANUFACTURER);
        MainActivity.put(manifest, "model", Build.MODEL);
        MainActivity.put(manifest, "api_level", Build.VERSION.SDK_INT);
        for (int i = 0; i < TYPES.length; i++) {
            Sensor sensor = sensors == null ? null : sensors.getDefaultSensor(TYPES[i]);
            MainActivity.put(manifest, NAMES[i], sensor == null ? "unavailable" : "supported");
        }
        MainActivity.put(manifest, "wifi_scan", wifiState());
        MainActivity.put(manifest, "wifi_rtt", feature(manager, PackageManager.FEATURE_WIFI_RTT));
        MainActivity.put(manifest, "uwb", feature(manager, "android.hardware.uwb"));
        MainActivity.put(manifest, "bluetooth_le", feature(manager, PackageManager.FEATURE_BLUETOOTH_LE));
        MainActivity.put(manifest, "camera", feature(manager, PackageManager.FEATURE_CAMERA_ANY));
        MainActivity.put(manifest, "camera_permission",
                activity.checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED
                        ? "granted" : "denied");
        MainActivity.put(manifest, "radio_measurements", "wifi_bssid_hash_rssi_frequency");
        return manifest;
    }

    private static String feature(PackageManager manager, String name) {
        return manager.hasSystemFeature(name) ? "supported" : "unavailable";
    }

    private String wifiState() {
        if (wifi == null || !activity.getPackageManager().hasSystemFeature(PackageManager.FEATURE_WIFI)) {
            return "unavailable";
        }
        if (activity.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                != PackageManager.PERMISSION_GRANTED) {
            return "permission denied (precise location required)";
        }
        if (!wifi.isWifiEnabled()) {
            return "Wi-Fi disabled";
        }
        LocationManager location = activity.getSystemService(LocationManager.class);
        if (Build.VERSION.SDK_INT >= 28 && location != null && !location.isLocationEnabled()) {
            return "location services disabled";
        }
        return "supported";
    }

    void start() {
        active = true;
        if (sensors != null) {
            for (int type : TYPES) {
                Sensor sensor = sensors.getDefaultSensor(type);
                if (sensor != null) {
                    sensors.registerListener(this, sensor, SensorManager.SENSOR_DELAY_GAME);
                }
            }
        }
        if (wifi != null) {
            IntentFilter filter = new IntentFilter(WifiManager.SCAN_RESULTS_AVAILABLE_ACTION);
            if (Build.VERSION.SDK_INT >= 33) {
                activity.registerReceiver(scanReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
            } else {
                activity.registerReceiver(scanReceiver, filter);
            }
            receiverRegistered = true;
        }
        tick();
    }

    void stop() {
        active = false;
        if (sensors != null) {
            sensors.unregisterListener(this);
        }
        if (receiverRegistered) {
            activity.unregisterReceiver(scanReceiver);
            receiverRegistered = false;
        }
    }

    @SuppressWarnings("deprecation")
    void tick() {
        String state = wifiState();
        if (!"supported".equals(state)) {
            wifiStatus = state;
            return;
        }
        long now = SystemClock.elapsedRealtime();
        if (now - lastScanRequestMs < SCAN_INTERVAL_MS) {
            return;
        }
        lastScanRequestMs = now;
        try {
            wifiStatus = wifi.startScan() ? "scan requested" : "scan rejected or throttled";
        } catch (SecurityException e) {
            wifiStatus = "scan permission denied";
        }
    }

    long lastScanRequestMs() {
        return lastScanRequestMs;
    }

    String status() {
        long age = newestObservationMs < 0 ? -1 : SystemClock.elapsedRealtime() - newestObservationMs;
        return "Wi-Fi " + wifiStatus + " · " + scans + " fresh scans"
                + " · " + wifiObservations + " captured observations"
                + (age < 0 ? " · no fresh observations" : " · newest " + age / 1000 + " s old")
                + "\nDropped sensor samples " + sensorDrops + " · dropped Wi-Fi observations " + wifiDrops;
    }

    JSONArray drainSensors() {
        JSONArray result = batch;
        batch = new JSONArray();
        return result;
    }

    JSONArray drainWifi() {
        JSONArray result = wifiBatch;
        wifiBatch = new JSONArray();
        return result;
    }

    @Override
    public void onSensorChanged(SensorEvent event) {
        if (!active) {
            return;
        }
        if (batch.length() >= MAX_SENSORS) {
            sensorDrops++;
            return;
        }
        String name = switch (event.sensor.getType()) {
            case Sensor.TYPE_ACCELEROMETER -> "accelerometer";
            case Sensor.TYPE_GYROSCOPE -> "gyroscope";
            case Sensor.TYPE_MAGNETIC_FIELD -> "magnetometer";
            default -> throw new IllegalStateException("Unexpected sensor type");
        };
        JSONArray values = new JSONArray();
        for (int i = 0; i < 3; i++) {
            if (!Float.isFinite(event.values[i])) {
                return;
            }
            MainActivity.add(values, event.values[i]);
        }
        JSONObject sample = new JSONObject();
        MainActivity.put(sample, "type", name);
        MainActivity.put(sample, "timestamp_ns", event.timestamp);
        MainActivity.put(sample, "values", values);
        batch.put(sample);
    }

    @Override
    public void onAccuracyChanged(Sensor sensor, int accuracy) {}

    private final BroadcastReceiver scanReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            if (!active || !WifiManager.SCAN_RESULTS_AVAILABLE_ACTION.equals(intent.getAction())) {
                return;
            }
            if (!intent.getBooleanExtra(WifiManager.EXTRA_RESULTS_UPDATED, false)) {
                wifiStatus = "scan produced no fresh results";
                return;
            }
            try {
                readScan();
            } catch (SecurityException e) {
                wifiStatus = "scan permission denied";
            }
        }
    };

    private void readScan() {
        JSONArray observations = new JSONArray();
        long newestUs = lastObservationUs;
        long nowMs = SystemClock.elapsedRealtime();
        for (ScanResult result : wifi.getScanResults()) {
            long ageMs = nowMs - result.timestamp / 1000;
            if (result.timestamp <= lastObservationUs || ageMs < 0 || ageMs > SCAN_INTERVAL_MS
                    || result.BSSID == null || result.level < -127 || result.level > 0
                    || result.frequency < 1 || result.frequency > 100000) {
                continue;
            }
            newestUs = Math.max(newestUs, result.timestamp);
            if (wifiBatch.length() + observations.length() == 256) {
                wifiDrops++;
                continue;
            }
            hash.update(salt);
            byte[] digest = hash.digest(result.BSSID.toLowerCase(Locale.ROOT).getBytes(StandardCharsets.US_ASCII));
            StringBuilder hex = new StringBuilder(64);
            for (byte b : digest) {
                hex.append(Character.forDigit((b >>> 4) & 15, 16));
                hex.append(Character.forDigit(b & 15, 16));
            }
            JSONObject observation = new JSONObject();
            MainActivity.put(observation, "bssid_hash", hex.toString());
            MainActivity.put(observation, "rssi", result.level);
            MainActivity.put(observation, "frequency", result.frequency);
            MainActivity.put(observation, "timestamp_ns", result.timestamp * 1000);
            MainActivity.put(observation, "age_ms", ageMs);
            observations.put(observation);
        }
        if (observations.length() == 0) {
            wifiStatus = "scan produced no new observations";
            return;
        }
        scans++;
        wifiObservations += observations.length();
        wifiStatus = "scan delivered " + observations.length() + " observations";
        newestObservationMs = newestUs / 1000;
        lastObservationUs = newestUs;
        for (int i = 0; i < observations.length(); i++) {
            wifiBatch.put(observations.opt(i));
        }
    }
}
