package win.vrbl.viewfindrr;

import com.google.zxing.BinaryBitmap;
import com.google.zxing.PlanarYUVLuminanceSource;
import com.google.zxing.ReaderException;
import com.google.zxing.common.HybridBinarizer;
import com.google.zxing.qrcode.QRCodeReader;

/** Pure Java; accepts only valid pairing invitations, not URLs or arbitrary QR data. */
final class QrDecoder {
    static String decode(byte[] frame, int width, int height) {
        if (frame == null || frame.length < width * height) return null;
        try {
            PlanarYUVLuminanceSource source = new PlanarYUVLuminanceSource(
                frame, width, height, 0, 0, width, height, false);
            BinaryBitmap image = new BinaryBitmap(new HybridBinarizer(source));
            String text = new QRCodeReader().decode(image).getText();
            Pairing.parse(text);
            return text;
        } catch (ReaderException | RuntimeException malformed) {
            return null;
        }
    }
}
