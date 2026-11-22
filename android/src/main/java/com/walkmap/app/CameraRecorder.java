package com.walkmap.app;

import android.graphics.ImageFormat;
import android.graphics.Rect;
import android.graphics.YuvImage;
import android.media.Image;
import android.os.SystemClock;
import android.util.Base64;

import com.google.ar.core.CameraIntrinsics;
import com.google.ar.core.Coordinates2d;
import com.google.ar.core.Frame;
import com.google.ar.core.exceptions.NotYetAvailableException;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicLong;
import java.util.concurrent.atomic.AtomicReference;

final class CameraRecorder {
    private static final int MAX_JPEG_BYTES = 512 * 1024;
    private static final int MAX_SIDE = 640;
    private final ExecutorService encoder = Executors.newSingleThreadExecutor();
    private final AtomicReference<JSONObject> ready = new AtomicReference<>();
    private final AtomicLong dropped = new AtomicLong();
    private final AtomicLong encoded = new AtomicLong();
    private volatile boolean busy;
    private long previousFrame = -1;

    // Only the GL producer can reserve the slot. The CPU Image never leaves that thread.
    FrameCopy copy(Frame frame) {
        if (busy || frame.getTimestamp() == previousFrame) {
            dropped.incrementAndGet();
            return null;
        }
        try (Image image = frame.acquireCameraImage()) {
            long captured = SystemClock.elapsedRealtimeNanos();
            CameraIntrinsics intrinsics = frame.getCamera().getImageIntrinsics();
            int[] dimensions = intrinsics.getImageDimensions();
            long imageTime = image.getTimestamp();
            if (image.getFormat() != ImageFormat.YUV_420_888
                    || image.getWidth() != dimensions[0] || image.getHeight() != dimensions[1]
                    || !safeTime(imageTime) || !safeTime(captured) || !safeTime(frame.getTimestamp())) {
                dropped.incrementAndGet();
                return null;
            }
            Rect rect = image.getCropRect();
            CameraPixels.Crop crop = new CameraPixels.Crop(rect.left, rect.top, rect.width(), rect.height());
            if (crop.width() < 2 || crop.height() < 2) {
                dropped.incrementAndGet();
                return null;
            }
            CameraPixels.Size size = CameraPixels.fit(crop, MAX_SIDE);
            double[] calibration = CameraPixels.intrinsics(intrinsics.getFocalLength(),
                    intrinsics.getPrincipalPoint(), crop, size);
            if (!CameraPixels.validIntrinsics(calibration, size)) {
                dropped.incrementAndGet();
                return null;
            }
            Image.Plane[] planes = image.getPlanes();
            byte[] nv21 = CameraPixels.nv21(plane(planes[0]), plane(planes[1]), plane(planes[2]), crop, size);
            float[] view = new float[4];
            frame.transformCoordinates2d(Coordinates2d.IMAGE_NORMALIZED,
                    new float[]{.5f, .5f, .75f, .5f}, Coordinates2d.VIEW, view);
            int rotation = CameraPixels.clockwiseRotation(view[2] - view[0], view[3] - view[1]);
            previousFrame = frame.getTimestamp();
            return new FrameCopy(nv21, size, calibration, imageTime, captured,
                    frame.getAndroidCameraTimestamp(), rotation);
        } catch (NotYetAvailableException | IllegalArgumentException | IndexOutOfBoundsException e) {
            dropped.incrementAndGet();
            return null;
        }
    }

    void encode(FrameCopy frame, JSONObject packet) {
        encode(packet, () -> cameraJson(frame));
    }

    void encode(JSONObject packet, Callable<JSONObject> encodeImage) {
        busy = true;
        encoder.execute(() -> {
            try {
                JSONObject camera = encodeImage.call();
                if (camera == null) {
                    dropped.incrementAndGet();
                } else {
                    packet.put("camera_frame", camera);
                    encoded.incrementAndGet();
                }
            } catch (Exception ignored) {
                dropped.incrementAndGet();
            } finally {
                // Publish the pose and any geometry even if encoding the optional image failed.
                ready.set(packet);
            }
        });
    }

    private static JSONObject cameraJson(FrameCopy frame) throws org.json.JSONException {
        int width = frame.size.width();
        int height = frame.size.height();
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        YuvImage image = new YuvImage(frame.nv21, ImageFormat.NV21, width, height, null);
        if (!image.compressToJpeg(new Rect(0, 0, width, height), 65, bytes)
                || bytes.size() == 0 || bytes.size() > MAX_JPEG_BYTES) {
            return null;
        }
        JSONObject camera = new JSONObject();
        camera.put("jpeg_base64", Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP));
        camera.put("width", width);
        camera.put("height", height);
        JSONArray calibration = new JSONArray();
        for (double value : frame.calibration) {
            calibration.put(value);
        }
        camera.put("intrinsics", calibration);
        camera.put("image_timestamp_ns", frame.imageTime);
        camera.put("capture_timestamp_ns", frame.captureTime);
        if (safeTime(frame.cameraTime)) {
            camera.put("android_camera_timestamp_ns", frame.cameraTime);
        }
        camera.put("rotation_degrees", frame.rotation);
        return camera;
    }

    JSONObject take() {
        JSONObject packet = ready.getAndSet(null);
        if (packet != null) {
            busy = false;
        }
        return packet;
    }

    boolean hasPacket() {
        return ready.get() != null;
    }

    void finish(Runnable callback) {
        encoder.execute(callback);
        encoder.shutdown();
    }

    void queueDropped() {
        dropped.incrementAndGet();
    }

    String status() {
        return "Video target 5 fps · " + encoded.get() + " encoded · " + dropped.get() + " frame drops";
    }

    private static CameraPixels.Plane plane(Image.Plane plane) {
        return new CameraPixels.Plane(plane.getBuffer(), plane.getRowStride(), plane.getPixelStride());
    }

    private static boolean safeTime(long timestamp) {
        return timestamp > 0 && timestamp <= (1L << 53) - 1;
    }

    record FrameCopy(byte[] nv21, CameraPixels.Size size, double[] calibration,
                     long imageTime, long captureTime, long cameraTime, int rotation) {}
}
