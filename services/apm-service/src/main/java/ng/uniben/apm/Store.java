package ng.uniben.apm;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.concurrent.atomic.AtomicLong;

/** Persistence for readings and alerts. PostgreSQL in the cluster; in-memory for local tests. */
public interface Store {

    void saveReading(String requestId, String patientId, String cls, int hr, int spo2) throws SQLException;

    /** status is "created" (normal path) or "pending" (fallback: alert queued for later delivery). */
    void saveAlert(String requestId, String patientId, int severity, String status) throws SQLException;

    static Store create(Config c) {
        return c.dbUrl.isBlank() ? new MemoryStore() : new PgStore(c);
    }

    /** Local-testing store: counts writes only. */
    final class MemoryStore implements Store {
        final AtomicLong readings = new AtomicLong();
        final AtomicLong alerts = new AtomicLong();

        @Override public void saveReading(String r, String p, String c, int hr, int spo2) { readings.incrementAndGet(); }
        @Override public void saveAlert(String r, String p, int s, String st) { alerts.incrementAndGet(); }
    }

    final class PgStore implements Store {
        private final HikariDataSource ds;

        PgStore(Config c) {
            HikariConfig hc = new HikariConfig();
            hc.setJdbcUrl(c.dbUrl);
            hc.setUsername(c.dbUser);
            hc.setPassword(c.dbPassword);
            hc.setMaximumPoolSize(c.dbPoolSize);
            hc.setConnectionTimeout(2_000);
            hc.setInitializationFailTimeout(-1); // start even if the database is not ready yet
            ds = new HikariDataSource(hc);
            createSchemaWithRetry();
        }

        private void createSchemaWithRetry() {
            String ddl = """
                    CREATE TABLE IF NOT EXISTS readings (
                        id BIGSERIAL PRIMARY KEY,
                        request_id TEXT NOT NULL,
                        patient_id TEXT NOT NULL,
                        cls TEXT NOT NULL,
                        hr INT, spo2 INT,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now());
                    CREATE TABLE IF NOT EXISTS alerts (
                        id BIGSERIAL PRIMARY KEY,
                        request_id TEXT NOT NULL,
                        patient_id TEXT NOT NULL,
                        severity INT NOT NULL,
                        status TEXT NOT NULL,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT now());
                    """;
            for (int attempt = 1; attempt <= 30; attempt++) {
                try (Connection con = ds.getConnection(); Statement st = con.createStatement()) {
                    st.execute(ddl);
                    return;
                } catch (SQLException e) {
                    System.err.println("Database not ready (attempt " + attempt + "): " + e.getMessage());
                    try { Thread.sleep(2_000); } catch (InterruptedException ie) { Thread.currentThread().interrupt(); return; }
                }
            }
            System.err.println("Giving up on schema creation; writes will fail until the database is reachable.");
        }

        @Override
        public void saveReading(String requestId, String patientId, String cls, int hr, int spo2) throws SQLException {
            try (Connection con = ds.getConnection();
                 PreparedStatement ps = con.prepareStatement(
                         "INSERT INTO readings (request_id, patient_id, cls, hr, spo2) VALUES (?,?,?,?,?)")) {
                ps.setString(1, requestId);
                ps.setString(2, patientId);
                ps.setString(3, cls);
                ps.setInt(4, hr);
                ps.setInt(5, spo2);
                ps.executeUpdate();
            }
        }

        @Override
        public void saveAlert(String requestId, String patientId, int severity, String status) throws SQLException {
            try (Connection con = ds.getConnection();
                 PreparedStatement ps = con.prepareStatement(
                         "INSERT INTO alerts (request_id, patient_id, severity, status) VALUES (?,?,?,?)")) {
                ps.setString(1, requestId);
                ps.setString(2, patientId);
                ps.setInt(3, severity);
                ps.setString(4, status);
                ps.executeUpdate();
            }
        }
    }
}
