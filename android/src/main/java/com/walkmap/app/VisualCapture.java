package com.walkmap.app;

import android.media.Image;
import android.opengl.GLES11Ext;
import android.opengl.GLES20;
import android.opengl.GLSurfaceView;
import android.os.SystemClock;
import android.util.Log;

import com.google.ar.core.Anchor;
import com.google.ar.core.CameraIntrinsics;
import com.google.ar.core.Coordinates2d;
import com.google.ar.core.Frame;
import com.google.ar.core.PointCloud;
import com.google.ar.core.Pose;
import com.google.ar.core.Session;
import com.google.ar.core.TrackingState;
import com.google.ar.core.exceptions.NotYetAvailableException;

import org.json.JSONArray;
import org.json.JSONObject;

import java.nio.ByteBuffer;
import java.nio.ByteOrder;
import java.nio.FloatBuffer;
import java.util.concurrent.atomic.AtomicReference;

import javax.microedition.khronos.egl.EGLConfig;
import javax.microedition.khronos.opengles.GL10;

final class VisualCapture implements GLSurfaceView.Renderer {
    private final Session session;
    private final boolean depthSupported;
    private final CameraRecorder recorder;
    private final int rotation;
    private final AtomicReference<JSONObject> latest = new AtomicReference<>();
    private final FloatBuffer quad = buffer();
    private final FloatBuffer uv = buffer();
    private int width;
    private int height;
    private int texture;
    private int program;
    private long lastSampleMs = -1000;
    private long lastVideoMs = -200;
    private long lastDepthTimestamp = -1;
    private String depthStatus = "Depth waiting";
    private int unavailableDepth;
    private int repeatedDepth;
    private int dimensionMismatches;
    private int timestampMismatches;
    private int emptyDepth;
    private Anchor origin;
    volatile String status = "Starting camera";
    volatile boolean failed;

    VisualCapture(Session session, boolean depthSupported, int rotation, boolean recording) {
        this.session = session;
        this.depthSupported = depthSupported;
        this.rotation = rotation;
        recorder = recording ? new CameraRecorder() : null;
        quad.put(new float[]{-1, -1, 1, -1, -1, 1, 1, 1}).rewind();
    }

    JSONObject take() {
        JSONObject geometry = latest.getAndSet(null);
        return geometry != null || recorder == null ? geometry : recorder.take();
    }

    boolean hasPacket() {
        return latest.get() != null || recorder != null && recorder.hasPacket();
    }

    void finishRecording(Runnable callback) {
        if (recorder == null) {
            callback.run();
        } else {
            recorder.finish(callback);
        }
    }

    void packetDropped(JSONObject packet) {
        if (recorder != null && packet.has("camera_frame")) {
            recorder.queueDropped();
        }
    }

    String displayStatus() {
        return recorder == null ? status : status + "\n" + recorder.status();
    }

    void detachOrigin() {
        if (origin != null) {
            origin.detach();
        }
    }

    @Override
    public void onSurfaceCreated(GL10 unused, EGLConfig config) {
        try {
            int[] names = new int[1];
            GLES20.glGenTextures(1, names, 0);
            texture = names[0];
            GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, texture);
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MIN_FILTER, GLES20.GL_LINEAR);
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_MAG_FILTER, GLES20.GL_LINEAR);
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_S, GLES20.GL_CLAMP_TO_EDGE);
            GLES20.glTexParameteri(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, GLES20.GL_TEXTURE_WRAP_T, GLES20.GL_CLAMP_TO_EDGE);
            session.setCameraTextureName(texture);
            program = GLES20.glCreateProgram();
            GLES20.glAttachShader(program, compile(GLES20.GL_VERTEX_SHADER,
                    "attribute vec2 position; attribute vec2 texCoord; varying vec2 uv;"
                            + "void main() { gl_Position = vec4(position, 0., 1.); uv = texCoord; }"));
            GLES20.glAttachShader(program, compile(GLES20.GL_FRAGMENT_SHADER,
                    "#extension GL_OES_EGL_image_external : require\n"
                            + "precision mediump float; varying vec2 uv; uniform samplerExternalOES camera;"
                            + "void main() { gl_FragColor = texture2D(camera, uv); }"));
            GLES20.glLinkProgram(program);
            int[] linked = new int[1];
            GLES20.glGetProgramiv(program, GLES20.GL_LINK_STATUS, linked, 0);
            if (linked[0] == 0) {
                throw new IllegalStateException("Unable to link camera preview");
            }
        } catch (RuntimeException e) {
            fail(e);
        }
    }

    @Override
    public void onSurfaceChanged(GL10 unused, int width, int height) {
        this.width = width;
        this.height = height;
        GLES20.glViewport(0, 0, width, height);
        session.setDisplayGeometry(rotation, width, height);
    }

    @Override
    public void onDrawFrame(GL10 unused) {
        if (failed || width == 0 || height == 0) {
            return;
        }
        try {
            GLES20.glClear(GLES20.GL_COLOR_BUFFER_BIT);
            Frame frame = session.update();
            if (frame.getTimestamp() == 0) {
                return;
            }
            drawPreview(frame);
            long now = SystemClock.elapsedRealtime();
            boolean geometry = now - lastSampleMs >= 1000 && latest.get() == null;
            CameraRecorder.FrameCopy image = null;
            if (recorder != null && now - lastVideoMs >= 200) {
                lastVideoMs = now;
                image = recorder.copy(frame);
            }
            if (geometry) {
                lastSampleMs = now;
            }
            if (image != null) {
                recorder.encode(image, sample(frame, geometry));
            } else if (geometry) {
                latest.set(sample(frame, true));
            }
        } catch (Exception e) {
            fail(e);
        }
    }

    private void fail(Exception e) {
        status = "Camera stopped (" + e.getClass().getSimpleName() + ")";
        failed = true;
    }

    private void drawPreview(Frame frame) {
        quad.rewind();
        uv.rewind();
        frame.transformCoordinates2d(Coordinates2d.OPENGL_NORMALIZED_DEVICE_COORDINATES,
                quad, Coordinates2d.TEXTURE_NORMALIZED, uv);
        quad.rewind();
        uv.rewind();
        GLES20.glUseProgram(program);
        GLES20.glActiveTexture(GLES20.GL_TEXTURE0);
        GLES20.glBindTexture(GLES11Ext.GL_TEXTURE_EXTERNAL_OES, texture);
        GLES20.glUniform1i(GLES20.glGetUniformLocation(program, "camera"), 0);
        int position = GLES20.glGetAttribLocation(program, "position");
        int texCoord = GLES20.glGetAttribLocation(program, "texCoord");
        GLES20.glEnableVertexAttribArray(position);
        GLES20.glEnableVertexAttribArray(texCoord);
        GLES20.glVertexAttribPointer(position, 2, GLES20.GL_FLOAT, false, 0, quad);
        GLES20.glVertexAttribPointer(texCoord, 2, GLES20.GL_FLOAT, false, 0, uv);
        GLES20.glDrawArrays(GLES20.GL_TRIANGLE_STRIP, 0, 4);
        GLES20.glDisableVertexAttribArray(position);
        GLES20.glDisableVertexAttribArray(texCoord);
    }

    private JSONObject sample(Frame frame, boolean geometry) {
        JSONObject payload = new JSONObject();
        TrackingState tracking = frame.getCamera().getTrackingState();
        Pose cameraWorld = frame.getCamera().getPose();
        if (origin == null && tracking == TrackingState.TRACKING) {
            origin = session.createAnchor(cameraWorld.extractTranslation());
        }
        if (origin != null) {
            TrackingState originTracking = origin.getTrackingState();
            if (originTracking == TrackingState.STOPPED) {
                tracking = TrackingState.STOPPED;
                status = "Origin tracking ended. Start a new capture to establish a new origin.";
                failed = true;
            } else if (originTracking == TrackingState.PAUSED && tracking == TrackingState.TRACKING) {
                tracking = TrackingState.PAUSED;
            }
        }
        putSourceTimestamp(payload, "frame_timestamp_ns", frame.getTimestamp());
        MainActivity.put(payload, "coordinate_system", "anchor_y_up");
        MainActivity.put(payload, "tracking", tracking.name());
        MainActivity.put(payload, "source", "arcore_sparse");
        JSONArray points = new JSONArray();
        if (tracking == TrackingState.TRACKING) {
            Pose worldToOrigin = worldToOrigin(origin.getPose());
            Pose pose = worldToOrigin.compose(cameraWorld);
            JSONArray coordinates = new JSONArray();
            for (float t : pose.getTranslation()) {
                MainActivity.add(coordinates, t);
            }
            for (float q : pose.getRotationQuaternion()) {
                MainActivity.add(coordinates, q);
            }
            MainActivity.put(payload, "pose", coordinates);
            if (geometry && depthSupported) {
                putSourceTimestamp(payload, "depth_timestamp_ns", readDepth(frame, pose, points));
            }
            if (!geometry) {
                return withPoints(payload, points);
            }
            if (points.length() > 0) {
                MainActivity.put(payload, "source", "arcore_depth");
                status = "Tracking · " + points.length() + " raw depth points";
            } else {
                putSourceTimestamp(payload, "pointcloud_timestamp_ns", readSparse(frame, worldToOrigin, points));
                status = "Tracking · " + points.length() + " sparse points"
                        + (depthSupported ? "" : " · depth unavailable");
            }
            if (depthSupported) {
                status += "\n" + depthStatus + "\nDepth skips: unavailable " + unavailableDepth
                        + " · repeated " + repeatedDepth + " · size " + dimensionMismatches
                        + " · empty " + emptyDepth + "\nDepth timestamp differences " + timestampMismatches;
                Log.d("WalkMapDepth", status.replace('\n', ' '));
            }
        } else if (!failed) {
            status = "Tracking " + tracking.name().toLowerCase(java.util.Locale.ROOT);
        }
        return withPoints(payload, points);
    }

    private static JSONObject withPoints(JSONObject payload, JSONArray points) {
        MainActivity.put(payload, "points", points);
        return payload;
    }

    static Pose worldToOrigin(Pose originWorld) {
        return originWorld.inverse();
    }

    private long readDepth(Frame frame, Pose cameraToOrigin, JSONArray points) {
        boolean acquiredDepth = false;
        try (Image depth = frame.acquireRawDepthImage16Bits()) {
            acquiredDepth = true;
            return readDepth(frame, cameraToOrigin, points, depth);
        } catch (NotYetAvailableException ignored) {
            unavailableDepth++;
            depthStatus = acquiredDepth ? "Depth confidence not yet available" : "Raw depth not yet available";
            return -1;
        }
    }

    private long readDepth(Frame frame, Pose cameraToOrigin, JSONArray points, Image depth)
            throws NotYetAvailableException {
        try (Image confidence = frame.acquireRawDepthConfidenceImage()) {
            long depthTimestamp = depth.getTimestamp();
            long confidenceTimestamp = confidence.getTimestamp();
            String pair = "depth " + depthTimestamp + " · confidence " + confidenceTimestamp;
            if (depthTimestamp != confidenceTimestamp) {
                timestampMismatches++;
            }
            if (depth.getWidth() != confidence.getWidth() || depth.getHeight() != confidence.getHeight()) {
                dimensionMismatches++;
                depthStatus = "Depth size mismatch " + depth.getWidth() + "×" + depth.getHeight()
                        + " / " + confidence.getWidth() + "×" + confidence.getHeight() + " · " + pair;
                return -1;
            }
            if (depthTimestamp == lastDepthTimestamp) {
                repeatedDepth++;
                depthStatus = "Repeated raw depth timestamp · " + pair;
                return -1;
            }
            // The confidence acquisition on the same Frame supplies pixelwise confidence.
            // ARCore's documented pairing does not impose timestamp equality.
            lastDepthTimestamp = depthTimestamp;

            CameraIntrinsics intrinsics = frame.getCamera().getTextureIntrinsics();
            int[] size = intrinsics.getImageDimensions();
            float[] focal = intrinsics.getFocalLength();
            float[] center = intrinsics.getPrincipalPoint();
            float sx = (float) depth.getWidth() / size[0];
            float sy = (float) depth.getHeight() / size[1];
            Image.Plane depthPlane = depth.getPlanes()[0];
            Image.Plane confidencePlane = confidence.getPlanes()[0];
            ByteBuffer depthBytes = depthPlane.getBuffer().order(ByteOrder.LITTLE_ENDIAN);
            ByteBuffer confidenceBytes = confidencePlane.getBuffer();
            int step = Math.max(2, Math.max(depth.getWidth(), depth.getHeight()) / 80);
            for (int y = 0; y < depth.getHeight(); y += step) {
                for (int x = 0; x < depth.getWidth(); x += step) {
                    int depthIndex = y * depthPlane.getRowStride() + x * depthPlane.getPixelStride();
                    int confidenceIndex = y * confidencePlane.getRowStride() + x * confidencePlane.getPixelStride();
                    int mm = depthBytes.getShort(depthIndex) & 0xffff;
                    int conf = confidenceBytes.get(confidenceIndex) & 0xff;
                    if (mm == 0 || conf < 64) {
                        continue;
                    }
                    float z = mm / 1000f;
                    float cameraX = (x - center[0] * sx) * z / (focal[0] * sx);
                    float cameraY = (center[1] * sy - y) * z / (focal[1] * sy);
                    float[] local = cameraToOrigin.transformPoint(new float[]{cameraX, cameraY, -z});
                    point(points, local[0], local[1], local[2], conf / 255f);
                }
            }
            if (points.length() == 0) {
                emptyDepth++;
                depthStatus = "No sampled depth pixels pass confidence filter · " + pair;
                return -1;
            }
            depthStatus = "Depth pair " + depth.getWidth() + "×" + depth.getHeight() + " · " + pair;
            return depthTimestamp;
        }
    }

    private static long readSparse(Frame frame, Pose worldToOrigin, JSONArray points) {
        try (PointCloud cloud = frame.acquirePointCloud()) {
            FloatBuffer values = cloud.getPoints();
            while (values.remaining() >= 4 && points.length() < 3000) {
                float[] local = worldToOrigin.transformPoint(new float[]{values.get(), values.get(), values.get()});
                point(points, local[0], local[1], local[2], values.get());
            }
            return cloud.getTimestamp();
        }
    }

    private static void putSourceTimestamp(JSONObject payload, String key, long timestamp) {
        if (timestamp >= 0 && timestamp <= (1L << 53) - 1) {
            MainActivity.put(payload, key, timestamp);
        }
    }

    private static void point(JSONArray points, float x, float y, float z, float confidence) {
        if (!Float.isFinite(x) || !Float.isFinite(y) || !Float.isFinite(z)
                || !Float.isFinite(confidence) || confidence < 0 || confidence > 1) {
            return;
        }
        JSONArray item = new JSONArray();
        MainActivity.add(item, x);
        MainActivity.add(item, y);
        MainActivity.add(item, z);
        MainActivity.add(item, confidence);
        points.put(item);
    }

    private static FloatBuffer buffer() {
        return ByteBuffer.allocateDirect(8 * Float.BYTES).order(ByteOrder.nativeOrder()).asFloatBuffer();
    }

    private static int compile(int type, String code) {
        int shader = GLES20.glCreateShader(type);
        GLES20.glShaderSource(shader, code);
        GLES20.glCompileShader(shader);
        int[] result = new int[1];
        GLES20.glGetShaderiv(shader, GLES20.GL_COMPILE_STATUS, result, 0);
        if (result[0] == 0) {
            throw new IllegalStateException("Unable to compile camera preview shader");
        }
        return shader;
    }
}
