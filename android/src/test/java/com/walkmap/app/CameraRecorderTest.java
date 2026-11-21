package com.walkmap.app;

import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertSame;
import static org.junit.Assert.assertTrue;

import org.json.JSONObject;
import org.junit.Test;

import java.io.IOException;
import java.util.concurrent.Callable;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

public final class CameraRecorderTest {
    @Test
    public void emptyJpegStillPublishesGeometry() throws Exception {
        assertGeometryRetained(() -> null);
    }

    @Test
    public void encoderExceptionStillPublishesGeometry() throws Exception {
        assertGeometryRetained(() -> {
            throw new IOException("fixture encoder failure");
        });
    }

    private static void assertGeometryRetained(Callable<JSONObject> encoder) throws Exception {
        CameraRecorder recorder = new CameraRecorder();
        JSONObject packet = new JSONObject("{\"tracking\":\"TRACKING\",\"points\":[[1,2,3,0.8]]}");
        recorder.encode(packet, encoder);
        CountDownLatch drained = new CountDownLatch(1);
        recorder.finish(drained::countDown);
        assertTrue(drained.await(5, TimeUnit.SECONDS));
        assertTrue(recorder.hasPacket());
        JSONObject delivered = recorder.take();
        assertSame(packet, delivered);
        assertFalse(delivered.has("camera_frame"));
        assertEquals(1, delivered.getJSONArray("points").length());
        assertTrue(recorder.status().contains("1 frame drops"));
        assertFalse(recorder.hasPacket());
    }
}
