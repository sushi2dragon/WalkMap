package com.walkmap.app;

import java.nio.ByteBuffer;

final class CameraPixels {
    private CameraPixels() {}

    record Plane(ByteBuffer buffer, int rowStride, int pixelStride) {
        byte at(int x, int y) {
            return buffer.get(buffer.position() + y * rowStride + x * pixelStride);
        }
    }

    record Crop(int left, int top, int width, int height) {
        int sourceX(int x, int outputWidth) {
            return left + (2 * x + 1) * width / (2 * outputWidth);
        }

        int sourceY(int y, int outputHeight) {
            return top + (2 * y + 1) * height / (2 * outputHeight);
        }
    }

    record Size(int width, int height) {}

    static Size fit(Crop crop, int maximum) {
        double scale = Math.min(1, (double) maximum / Math.max(crop.width, crop.height));
        return new Size(Math.max(2, (int) (crop.width * scale) & ~1),
                Math.max(2, (int) (crop.height * scale) & ~1));
    }

    static byte[] nv21(Plane y, Plane u, Plane v, Crop crop, Size size) {
        int width = size.width;
        int height = size.height;
        byte[] data = new byte[width * height * 3 / 2];
        int index = 0;
        for (int row = 0; row < height; row++) {
            int sourceY = crop.sourceY(row, height);
            for (int col = 0; col < width; col++) {
                data[index++] = y.at(crop.sourceX(col, width), sourceY);
            }
        }
        for (int row = 0; row < height; row += 2) {
            int sourceY = (crop.top + (row + 1) * crop.height / height) / 2;
            for (int col = 0; col < width; col += 2) {
                int sourceX = (crop.left + (col + 1) * crop.width / width) / 2;
                data[index++] = v.at(sourceX, sourceY);
                data[index++] = u.at(sourceX, sourceY);
            }
        }
        return data;
    }

    static double[] intrinsics(float[] focal, float[] center, Crop crop, Size size) {
        double sx = (double) size.width / crop.width;
        double sy = (double) size.height / crop.height;
        return new double[]{focal[0] * sx, focal[1] * sy,
                (center[0] - crop.left + .5) * sx - .5,
                (center[1] - crop.top + .5) * sy - .5};
    }

    static boolean validIntrinsics(double[] calibration, Size size) {
        return calibration[0] > 0 && calibration[0] <= 10_000
                && calibration[1] > 0 && calibration[1] <= 10_000
                && calibration[2] >= 0 && calibration[2] < size.width
                && calibration[3] >= 0 && calibration[3] < size.height;
    }

    static int clockwiseRotation(float dx, float dy) {
        return Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? 0 : 180) : (dy > 0 ? 90 : 270);
    }
}
