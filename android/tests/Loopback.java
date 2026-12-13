package win.vrbl.viewfindrr;

import java.io.DataInputStream;
import java.io.IOException;
import org.json.JSONObject;

/** Decode desktop-rendered pixels using the actual Android app's plain-Java code. */
public final class Loopback {
    private static void invalid(String raw) {
        try { Pairing.parse(raw); throw new AssertionError("Invalid invitation accepted"); }
        catch (IllegalArgumentException expected) { }
    }

    public static void main(String[] args) throws Exception {
        DataInputStream in = new DataInputStream(System.in);
        int edge = in.readInt();
        byte[] pixels = new byte[edge * edge];
        in.readFully(pixels);
        String qr = QrDecoder.decode(pixels, edge, edge);
        if (qr == null) throw new AssertionError("Desktop QR did not decode");
        Pairing pairing = Pairing.parse(qr);
        invalid("https://example.com");
        invalid(qr.replace("127.0.0.1", "8.8.8.8"));
        invalid(qr.replace("127.0.0.1", "example.com"));
        invalid(qr.replace("127.0.0.1", "172.32.0.1"));
        invalid(qr + ":extra");
        Pairing.parse(qr.replace("127.0.0.1", "100.64.0.1"));
        Pairing.parse(qr.replace("127.0.0.1", "192.168.0.1"));
        String address = pairing.host + ":" + pairing.port;
        String fingerprint = pairing.fingerprint.substring(0, 16);
        String badFingerprint = (fingerprint.startsWith("0") ? "1" : "0") + fingerprint.substring(1);
        try (RemoteClient invalid = new RemoteClient(Pairing.manual(address, badFingerprint, pairing.pin))) {
            try { invalid.connect(); throw new AssertionError("Accepted wrong certificate"); }
            catch (IOException expected) {
                if (!expected.getMessage().contains("identity")) throw expected;
            }
        }
        if ("manual".equals(args[0])) pairing = Pairing.manual(address, fingerprint, pairing.pin);
        try (RemoteClient client = new RemoteClient(pairing)) {
            client.connect();
            client.ping();
            JSONObject state = client.state();
            if (!"100".equals(state.getJSONObject("current").getString("iso"))
                || state.getJSONArray("actions").length() != 3) throw new AssertionError();
            client.action("zoom_in");
            client.action("zoom_out");
            client.action("focus");
            try { client.set("iso", "NOT_OFFERED"); throw new AssertionError("Bad ISO accepted"); }
            catch (IOException expected) { }
            client.set("iso", "400");
            state = client.state();
            if (!"400".equals(state.getJSONObject("current").getString("iso"))) throw new AssertionError();
        }
    }
}
