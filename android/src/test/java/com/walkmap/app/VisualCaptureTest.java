package com.walkmap.app;

import static org.junit.Assert.assertArrayEquals;

import com.google.ar.core.Pose;

import org.junit.Test;

public final class VisualCaptureTest {
    private static final float EPSILON = 0.0001f;

    @Test
    public void cameraAndPointStayInSameAnchorSpaceAfterWorldRebase() {
        float halfSqrt = (float) Math.sqrt(0.5);
        Pose anchor = new Pose(new float[]{10, 2, -4}, new float[]{0, halfSqrt, 0, halfSqrt});
        Pose camera = Pose.makeTranslation(7, 3, -6);
        float[] point = {11, 4, -7};
        Pose rebase = new Pose(new float[]{-8, 3, 21}, new float[]{0, -halfSqrt, 0, halfSqrt});

        Pose firstFrame = VisualCapture.worldToOrigin(anchor);
        Pose nextFrame = VisualCapture.worldToOrigin(rebase.compose(anchor));
        assertArrayEquals(new float[]{3, 2, 1}, firstFrame.transformPoint(point), EPSILON);
        assertArrayEquals(firstFrame.transformPoint(point),
                nextFrame.transformPoint(rebase.transformPoint(point)), EPSILON);
        Pose firstCamera = firstFrame.compose(camera);
        Pose nextCamera = nextFrame.compose(rebase.compose(camera));
        assertArrayEquals(firstCamera.getTranslation(), nextCamera.getTranslation(), EPSILON);
        assertArrayEquals(firstCamera.getRotationQuaternion(), nextCamera.getRotationQuaternion(), EPSILON);
    }
}
