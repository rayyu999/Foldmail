package com.foldmail.android;

import android.graphics.Bitmap;
import android.graphics.BitmapFactory;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.DecodeHintType;
import com.google.zxing.LuminanceSource;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.RGBLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.ByteBuffer;
import java.util.Collections;

/** Only QR codes. Never pass a decoded URI to an activity or write an image to disk. */
final class TransferQr {
    private static final int MAX_BYTES = 8 * 1024 * 1024;

    private static String read(LuminanceSource source) {
        try {
            BinaryBitmap bitmap = new BinaryBitmap(new HybridBinarizer(source));
            return new QRCodeReader().decode(bitmap,
                    Collections.singletonMap(DecodeHintType.TRY_HARDER, Boolean.TRUE)).getText();
        } catch (ReaderException | RuntimeException unreadable) {
            return null;
        }
    }

    static String frame(ByteBuffer luma, int width, int height, int stride) {
        // YUV_420_888's Y plane has pixel stride 1. The final row can omit its padding.
        if (width < 1 || height < 1 || stride < width || (long) width * height > 4096 * 2160
                || (long) stride * (height - 1) + width > luma.remaining()) return null;
        ByteBuffer data = luma.duplicate();
        int start = data.position();
        byte[] pixels = new byte[width * height];
        for (int y = 0; y < height; ++y) {
            data.position(start + y * stride);
            data.get(pixels, y * width, width);
        }
        return read(new PlanarYUVLuminanceSource(pixels, width, height, 0, 0, width, height, false));
    }

    static String image(InputStream input) throws IOException {
        if (input == null) throw new IOException();
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        byte[] chunk = new byte[16384];
        int count;
        while ((count = input.read(chunk)) != -1) {
            if (count == 0 || bytes.size() + count > MAX_BYTES) throw new IOException();
            bytes.write(chunk, 0, count);
        }
        // Inspect and decode the same bytes. Content providers can change between reads.
        byte[] raw = bytes.toByteArray();
        BitmapFactory.Options options = new BitmapFactory.Options();
        options.inJustDecodeBounds = true;
        BitmapFactory.decodeByteArray(raw, 0, raw.length, options);
        if (options.outWidth <= 0 || options.outHeight <= 0
                || options.outWidth > 8192 || options.outHeight > 8192
                || (long) options.outWidth * options.outHeight > 32000000) throw new IOException();
        options.inJustDecodeBounds = false;
        options.inSampleSize = 1;
        while (Math.max(options.outWidth, options.outHeight) > 2048 * options.inSampleSize) {
            options.inSampleSize *= 2;
        }
        Bitmap bitmap = BitmapFactory.decodeByteArray(raw, 0, raw.length, options);
        if (bitmap == null) throw new IOException();
        try {
            int width = bitmap.getWidth(), height = bitmap.getHeight();
            int[] pixels = new int[width * height];
            bitmap.getPixels(pixels, 0, width, 0, 0, width, height);
            return read(new RGBLuminanceSource(width, height, pixels));
        } finally {
            bitmap.recycle();
        }
    }
}
