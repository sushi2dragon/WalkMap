package com.walkmap.app;

import android.content.SharedPreferences;

import org.json.JSONObject;

import java.io.IOException;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.ArrayDeque;
import java.util.UUID;

final class Upload {
    private static final int CAPACITY = 24;
    private final ArrayDeque<Packet> queue = new ArrayDeque<>();
    private final URL endpoint;
    private final String token;
    private final String manifest;
    private final SharedPreferences preferences;
    private final String run = UUID.randomUUID().toString();
    private long sequence;
    private long acknowledged;
    private long dropped;
    private boolean stopping;
    private boolean finished;
    private boolean failed;
    private String status = "Opening receiver session";
    private String session;

    private record Packet(long sequence, String body) {}

    Upload(URL endpoint, String token, JSONObject device, SharedPreferences preferences) throws org.json.JSONException {
        this.endpoint = endpoint;
        this.token = token;
        this.preferences = preferences;
        manifest = new JSONObject().put("device", device).toString();
        preferences.edit().putString("pending_capture", run).commit();
        new Thread(this::run, "walkmap-uploader").start();
    }

    synchronized boolean offer(JSONObject payload) throws org.json.JSONException {
        if (stopping || failed || queue.size() >= CAPACITY) {
            dropped++;
            return false;
        }
        payload.put("sequence", sequence);
        queue.addLast(new Packet(sequence++, payload.toString()));
        notifyAll();
        return true;
    }

    synchronized void stop() {
        stopping = true;
        notifyAll();
    }

    synchronized boolean done() {
        return finished;
    }

    synchronized boolean failed() {
        return failed;
    }

    synchronized boolean ready() {
        return session != null;
    }

    synchronized String status() {
        return status + "\nAcknowledged " + acknowledged + " · pending " + queue.size()
                + " · dropped batches " + dropped + (session == null ? "" : "\nSession " + session);
    }

    private synchronized void setStatus(String nextStatus) {
        status = nextStatus;
    }

    private void run() {
        try {
            // A lost creation response is ambiguous. There is no creation idempotency key.
            JSONObject created = request("POST", "/api/sessions", manifest);
            String id = UUID.fromString(created.getString("id")).toString();
            synchronized (this) {
                session = id;
                status = "Receiver session open";
            }
            String path = "/api/sessions/" + id;
            while (true) {
                Packet packet;
                synchronized (this) {
                    while (queue.isEmpty() && !stopping) {
                        wait();
                    }
                    packet = queue.peekFirst();
                }
                if (packet == null) {
                    setStatus("Finishing receiver session");
                    retry(path + "/finish", "{}");
                    synchronized (this) {
                        finished = true;
                        status = "Receiver confirmed finish";
                    }
                    clearMarker();
                    return;
                }

                JSONObject result = retry(path + "/packets", packet.body());
                if (!result.optBoolean("accepted") || result.optLong("sequence", -1) != packet.sequence()) {
                    throw new IOException("Unexpected packet acknowledgment");
                }

                synchronized (this) {
                    queue.removeFirst();
                    acknowledged++;
                    status = "Uploading";
                }
            }
        } catch (Exception e) {
            synchronized (this) {
                failed = true;
                String reason = e instanceof HttpFailure ? e.getMessage() : e.getClass().getSimpleName();
                status = session == null ? "Session creation unconfirmed (" + reason + ")"
                        : "Upload halted (" + reason + "). Pending packets were not acknowledged.";
            }
        }
    }

    private void clearMarker() {
        if (run.equals(preferences.getString("pending_capture", ""))) {
            preferences.edit().remove("pending_capture").apply();
        }
    }

    private JSONObject retry(String path, String body) throws Exception {
        long backoff = 500;
        while (true) {
            try {
                return request("POST", path, body);
            } catch (IOException e) {
                if (e instanceof HttpFailure failure && failure.code < 500
                        && failure.code != 408 && failure.code != 429) {
                    throw e;
                }
                setStatus("Receiver unavailable. Retrying unchanged request.");
                Thread.sleep(backoff);
                backoff = Math.min(backoff * 2, 8000);
            }
        }
    }

    static void health(URL endpoint) throws Exception {
        request(endpoint, null, "GET", "/api/health", null);
    }

    private JSONObject request(String method, String path, String body) throws Exception {
        return request(endpoint, token, method, path, body);
    }

    private static JSONObject request(URL endpoint, String token, String method, String path, String body)
            throws Exception {
        HttpURLConnection connection = (HttpURLConnection) new URL(endpoint, path).openConnection();
        try {
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(4000);
            connection.setReadTimeout(5000);
            connection.setRequestMethod(method);
            if (token != null) {
                connection.setRequestProperty("Authorization", "Bearer " + token);
            }
            if (body != null) {
                byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
                connection.setDoOutput(true);
                connection.setRequestProperty("Content-Type", "application/json");
                connection.setFixedLengthStreamingMode(bytes.length);
                try (var stream = connection.getOutputStream()) {
                    stream.write(bytes);
                }
            }
            int code = connection.getResponseCode();
            if (code < 200 || code >= 300) {
                throw new HttpFailure(code);
            }
            try (InputStream input = connection.getInputStream()) {
                byte[] result = new byte[4096];
                int length = 0;
                while (length < result.length) {
                    int read = input.read(result, length, result.length - length);
                    if (read == -1) {
                        String response = new String(result, 0, length, StandardCharsets.UTF_8);
                        try {
                            return new JSONObject(response);
                        } catch (org.json.JSONException e) {
                            throw new IOException("Invalid receiver response", e);
                        }
                    }
                    length += read;
                }
                throw new IOException("Receiver response too large");
            }
        } finally {
            connection.disconnect();
        }
    }

    private static final class HttpFailure extends IOException {
        final int code;

        HttpFailure(int code) {
            super("HTTP " + code);
            this.code = code;
        }
    }
}
