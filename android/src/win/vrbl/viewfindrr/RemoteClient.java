package win.vrbl.viewfindrr;

import org.json.JSONException;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.Closeable;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.cert.CertificateException;
import java.security.cert.X509Certificate;
import java.util.Locale;
import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLHandshakeException;
import javax.net.ssl.SSLSocket;
import javax.net.ssl.TrustManager;
import javax.net.ssl.X509TrustManager;

/** One foreground connection. Only close() may be called off the network executor. */
final class RemoteClient implements Closeable {
    private final Pairing pairing;
    private final Socket raw = new Socket();
    private SSLSocket tls;
    private BufferedInputStream input;

    RemoteClient(Pairing pairing) { this.pairing = pairing; }

    void connect() throws IOException {
        try {
            SSLContext context = SSLContext.getInstance("TLS");
            context.init(null, new TrustManager[]{new Pinned(pairing.fingerprint)}, null);
            raw.connect(new InetSocketAddress(pairing.host, pairing.port), 5000);
            tls = (SSLSocket) context.getSocketFactory().createSocket(
                raw, pairing.host, pairing.port, true);
            tls.setSoTimeout(6000);
            tls.startHandshake(); // The PIN never crosses an unverified connection.
            input = new BufferedInputStream(tls.getInputStream());
            exchange(52000, "op", "pair", "pin", pairing.pin);
        } catch (GeneralSecurityException | SSLHandshakeException e) {
            close();
            throw new IOException("Desktop identity mismatch. Check the fingerprint or scan again.", e);
        } catch (IOException | SecurityException e) {
            close();
            throw new IOException("Could not pair. Check the network, code and desktop approval.", e);
        }
    }

    void ping() throws IOException { exchange(5000, "op", "ping"); }
    JSONObject state() throws IOException { return exchange(28000, "op", "state"); }
    void action(String name) throws IOException { exchange(28000, "op", "action", "name", name); }
    void set(String name, String value) throws IOException {
        exchange(28000, "op", "set", "name", name, "value", value);
    }

    // Only an explicit, well-formed rejection permits reuse. An ambiguous read
    // (e.g. a timeout after the camera moved) must not become the next reply.
    private static final class Rejected extends IOException {
        Rejected() { super("Request declined. Check the desktop and camera."); }
    }

    private JSONObject exchange(int timeout, String... pairs) throws IOException {
        if (raw.isClosed()) throw new IOException("Desktop disconnected.");
        try {
            JSONObject request = new JSONObject();
            for (int i = 0; i < pairs.length; i += 2) request.put(pairs[i], pairs[i + 1]);
            tls.setSoTimeout(timeout);
            tls.getOutputStream().write((request.toString() + "\n").getBytes(StandardCharsets.UTF_8));
            ByteArrayOutputStream line = new ByteArrayOutputStream();
            while (line.size() <= 65536) {
                int next = input.read();
                if (next == -1) throw new IOException("Desktop disconnected.");
                if (next == '\n') {
                    JSONObject response = new JSONObject(new String(line.toByteArray(), StandardCharsets.UTF_8));
                    if (!Boolean.TRUE.equals(response.get("ok")))
                        throw new Rejected();
                    return response;
                }
                line.write(next);
            }
            throw new IOException("Invalid desktop response.");
        } catch (Rejected e) {
            throw e;
        } catch (IOException | JSONException e) {
            close();
            throw new IOException("Connection ended. Pair again on the desktop.", e);
        }
    }

    @Override public void close() {
        // Close the transport, not a TLS close_notify that could block the Android UI.
        try { raw.close(); } catch (IOException ignored) { }
    }

    private static final class Pinned implements X509TrustManager {
        private final String fingerprint;
        Pinned(String fingerprint) { this.fingerprint = fingerprint; }
        @Override public void checkServerTrusted(X509Certificate[] chain, String type)
                throws CertificateException {
            if (chain == null || chain.length != 1) throw new CertificateException();
            try {
                chain[0].checkValidity();
                byte[] digest = MessageDigest.getInstance("SHA-256").digest(chain[0].getEncoded());
                StringBuilder actual = new StringBuilder(64);
                for (byte b : digest) actual.append(String.format(Locale.ROOT, "%02x", b & 255));
                if (!actual.toString().startsWith(fingerprint)) throw new CertificateException();
            } catch (GeneralSecurityException e) {
                throw new CertificateException("Desktop certificate did not match.", e);
            }
        }
        @Override public void checkClientTrusted(X509Certificate[] chain, String type)
                throws CertificateException { throw new CertificateException(); }
        @Override public X509Certificate[] getAcceptedIssuers() { return new X509Certificate[0]; }
    }
}
