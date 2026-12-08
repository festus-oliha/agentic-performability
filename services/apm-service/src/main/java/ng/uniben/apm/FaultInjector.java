package ng.uniben.apm;

import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.MeterRegistry;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CompletableFuture;
import java.util.concurrent.ThreadLocalRandom;
import java.util.concurrent.TimeUnit;

/**
 * Built-in fault switch for the latency and resource-exhaustion faults (Table 3.4).
 *
 * Latency: every call this service makes to its downstream service is held back by
 *   delayMs +/- jitterMs before it is sent, the same effect as a network delay on that link.
 *   The delay happens inside the time-limited call, so the time limiter, retries and circuit
 *   breaker see it exactly as they would see a slow network.
 *
 * CPU: cpuWorkers threads each keep a core busy for cpuLoad % of every 100 ms period.
 *   They run inside the service's own container, so they compete for its CPU limit.
 *
 * A fault switches itself off after durationS seconds, so a fault is never left behind
 * if the harness stops. Set through POST /admin/fault; cleared through POST /admin/fault/clear.
 */
public final class FaultInjector {

    /** One fault setting; immutable. */
    public record Fault(int delayMs, int jitterMs, int cpuWorkers, int cpuLoad, long expiresAtMs) {
        static final Fault NONE = new Fault(0, 0, 0, 0, 0);

        boolean active() {
            return System.currentTimeMillis() < expiresAtMs;
        }

        boolean sameAs(Fault o) {
            return delayMs == o.delayMs && jitterMs == o.jitterMs
                    && cpuWorkers == o.cpuWorkers && cpuLoad == o.cpuLoad;
        }

        Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            boolean on = active();
            m.put("active", on);
            m.put("delayMs", on ? delayMs : 0);
            m.put("jitterMs", on ? jitterMs : 0);
            m.put("cpuWorkers", on ? cpuWorkers : 0);
            m.put("cpuLoad", on ? cpuLoad : 0);
            m.put("remainingS", on ? (expiresAtMs - System.currentTimeMillis()) / 1000 : 0);
            return m;
        }
    }

    private volatile Fault fault = Fault.NONE;
    private final List<Thread> workers = new ArrayList<>();

    public FaultInjector(MeterRegistry registry) {
        Gauge.builder("apm_fault_delay_ms", this, f -> f.current().active() ? f.current().delayMs() : 0)
                .description("Injected delay on downstream calls (ms); 0 when no fault is active")
                .register(registry);
        Gauge.builder("apm_fault_cpu_workers", this, f -> f.current().active() ? f.current().cpuWorkers() : 0)
                .description("Injected CPU-load threads; 0 when no fault is active")
                .register(registry);
    }

    public Fault current() {
        return fault;
    }

    /**
     * Sets a fault for durationS seconds. Repeating the same fault only extends its end time,
     * so the harness can safely re-send it (for example to replicas added by the autoscaler).
     */
    public synchronized Fault set(int delayMs, int jitterMs, int cpuWorkers, int cpuLoad, int durationS) {
        if (delayMs < 0 || delayMs > 10_000) throw new IllegalArgumentException("delayMs must be 0..10000");
        if (jitterMs < 0 || jitterMs > delayMs) throw new IllegalArgumentException("jitterMs must be 0..delayMs");
        if (cpuWorkers < 0 || cpuWorkers > 8) throw new IllegalArgumentException("cpuWorkers must be 0..8");
        if (cpuLoad < 0 || cpuLoad > 100) throw new IllegalArgumentException("cpuLoad must be 0..100");
        if (durationS < 0 || durationS > 3600) throw new IllegalArgumentException("durationS must be 0..3600");

        Fault next = new Fault(delayMs, jitterMs, cpuWorkers, cpuLoad,
                System.currentTimeMillis() + TimeUnit.SECONDS.toMillis(durationS));
        boolean restartWorkers = !(fault.active() && fault.sameAs(next));
        fault = next;
        if (restartWorkers) {
            stopWorkers();
            startWorkers(next);
        }
        return next;
    }

    public synchronized void clear() {
        fault = Fault.NONE;
        stopWorkers();
    }

    /** Completes after the injected delay (immediately when no latency fault is active). */
    public CompletableFuture<Void> beforeCall() {
        Fault f = fault;
        if (!f.active() || f.delayMs() == 0) {
            return CompletableFuture.completedFuture(null);
        }
        int jitter = f.jitterMs() == 0 ? 0 : ThreadLocalRandom.current().nextInt(-f.jitterMs(), f.jitterMs() + 1);
        long wait = Math.max(0, f.delayMs() + jitter);
        return CompletableFuture.runAsync(() -> { },
                CompletableFuture.delayedExecutor(wait, TimeUnit.MILLISECONDS));
    }

    // ---------------------------------------------------------------- CPU load

    private void startWorkers(Fault f) {
        for (int i = 0; i < f.cpuWorkers(); i++) {
            Thread t = new Thread(() -> cpuLoop(f), "fault-cpu-" + i);
            t.setDaemon(true);
            t.start();
            workers.add(t);
        }
    }

    private void stopWorkers() {
        workers.forEach(Thread::interrupt);
        workers.clear();
    }

    /** Busy for cpuLoad ms, idle for the rest of each 100 ms period, until the fault ends or changes. */
    private void cpuLoop(Fault f) {
        long busyMs = f.cpuLoad();
        long idleMs = 100 - busyMs;
        while (fault == f && f.active() && !Thread.currentThread().isInterrupted()) {
            App.burnCpu((int) busyMs);
            if (idleMs > 0) {
                try {
                    Thread.sleep(idleMs);
                } catch (InterruptedException e) {
                    return;
                }
            }
        }
    }
}
