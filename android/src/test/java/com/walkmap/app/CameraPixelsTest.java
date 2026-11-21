package com.walkmap.app;

import static org.junit.Assert.assertArrayEquals;
import static org.junit.Assert.assertEquals;
import static org.junit.Assert.assertFalse;
import static org.junit.Assert.assertTrue;

import java.nio.ByteBuffer;

import org.junit.Test;

public final class CameraPixelsTest {
    @Test
    public void croppedPaddedImageWithInterleavedChromaBecomesNv21() {
        byte[] paddedY = {
                99,
                0, 1, 2, 3, 4, 5, 99, 99,
                10, 11, 12, 13, 14, 15, 99, 99,
                20, 21, 22, 23, 24, 25, 99, 99,
                30, 31, 32, 33, 34, 35
        };
        byte[] vu = {61, 71, 62, 72, 63, 73, 99, 99, 64, 74, 65, 75, 66, 76};
        ByteBuffer y = ByteBuffer.wrap(paddedY);
        y.position(1);
        ByteBuffer v = ByteBuffer.wrap(vu);
        v.limit(vu.length - 1);
        ByteBuffer u = ByteBuffer.wrap(vu);
        u.position(1);
        byte[] actual = CameraPixels.nv21(new CameraPixels.Plane(y, 8, 1),
                new CameraPixels.Plane(u, 8, 2), new CameraPixels.Plane(v, 8, 2),
                new CameraPixels.Crop(2, 2, 4, 2), new CameraPixels.Size(4, 2));
        assertArrayEquals(new byte[]{22, 23, 24, 25, 32, 33, 34, 35, 65, 75, 66, 76}, actual);
        assertEquals(1, y.position());
        assertEquals(0, v.position());
        assertEquals(1, u.position());
    }

    @Test
    public void reducedNv21SamplesBothAxesAtPixelCenters() {
        byte[] luma = {0, 1, 2, 3, 10, 11, 12, 13, 20, 21, 22, 23, 30, 31, 32, 33};
        byte[] u = {51, 52, 53, 54};
        byte[] v = {61, 62, 63, 64};
        assertArrayEquals(new byte[]{11, 13, 31, 33, 64, 54},
                CameraPixels.nv21(new CameraPixels.Plane(ByteBuffer.wrap(luma), 4, 1),
                        new CameraPixels.Plane(ByteBuffer.wrap(u), 2, 1),
                        new CameraPixels.Plane(ByteBuffer.wrap(v), 2, 1),
                        new CameraPixels.Crop(0, 0, 4, 4), new CameraPixels.Size(2, 2)));
    }

    @Test
    public void targetDimensionsAndProjectionUseTheSameCropAndScale() {
        CameraPixels.Crop crop = new CameraPixels.Crop(8, 12, 1280, 720);
        CameraPixels.Size size = CameraPixels.fit(crop, 640);
        assertEquals(new CameraPixels.Size(640, 360), size);
        assertArrayEquals(new double[]{500, 510, 315.75, 173.75},
                CameraPixels.intrinsics(new float[]{1000, 1020}, new float[]{640, 360}, crop, size), 0);
        assertEquals(new CameraPixels.Size(480, 640),
                CameraPixels.fit(new CameraPixels.Crop(0, 0, 960, 1280), 640));
    }

    @Test
    public void clockwiseRotationUsesAndroidViewAxes() {
        assertEquals(0, CameraPixels.clockwiseRotation(1, 0));
        assertEquals(90, CameraPixels.clockwiseRotation(0, 1));
        assertEquals(180, CameraPixels.clockwiseRotation(-1, 0));
        assertEquals(270, CameraPixels.clockwiseRotation(0, -1));
    }

    @Test
    public void cropMayMovePrincipalPointOutsideEncodedImage() {
        CameraPixels.Crop crop = new CameraPixels.Crop(300, 100, 640, 360);
        CameraPixels.Size size = CameraPixels.fit(crop, 640);
        assertFalse(CameraPixels.validIntrinsics(
                CameraPixels.intrinsics(new float[]{550, 550}, new float[]{299, 280}, crop, size), size));
        assertFalse(CameraPixels.validIntrinsics(new double[]{550, 550, 320, 360}, size));
        assertFalse(CameraPixels.validIntrinsics(new double[]{Double.POSITIVE_INFINITY, 550, 320, 180}, size));
        assertTrue(CameraPixels.validIntrinsics(new double[]{550, 550, 320, 180}, size));
    }
}
