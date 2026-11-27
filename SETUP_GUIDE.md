# Step-by-Step Setup Guide

This guide takes you from a fresh laptop to a working testbed and your first experimental results.
Follow the steps in order. Each step ends with a **check** so you know it worked before moving on.

Time needed: about 2 hours for Steps 1–6 (mostly downloads), then the experiments run on their own.

---

## Step 1. Prepare the laptop (Windows only)

Skip to Step 2 if you use macOS or Linux.

1. Open **PowerShell as Administrator** and run:
   ```powershell
   wsl --install -d Ubuntu
   ```
      - **General:** untick "Use containerd for pulling and storing images" (needed for `kind load` to work).
      
2. Restart the laptop. Ubuntu opens and asks for a username and password; create them.
3. Install **Docker Desktop** from https://docs.docker.com/desktop/setup/install/windows-install/
4. Open Docker Desktop → **Settings**:
   - **General:** tick "Use the WSL 2 based engine".
   - **Resources → WSL integration:** turn on **Ubuntu**.
   - **Resources → Advanced:** set Memory to **8 GB** and CPUs to at least **4**.
   - Click **Apply & restart**.
5. In VS Code, install the **WSL** extension (by Microsoft). Then press `Ctrl+Shift+P`, type
   `WSL: Connect to WSL`, and press Enter. From now on, every command in this guide is typed in the
   VS Code terminal (`Ctrl+``) while connected to WSL.

**Check:** in the VS Code terminal, `docker run hello-world` prints "Hello from Docker!".

---

## Step 2. Install the tools

Copy and run each block in the terminal (Ubuntu/WSL or Linux). On macOS, use the install links in
the README instead.

```bash
# Basic utilities
sudo apt-get update && sudo apt-get install -y curl git unzip python3 python3-pip

# kubectl
curl -LO "https://dl.k8s.io/release/$(curl -L -s https://dl.k8s.io/release/stable.txt)/bin/linux/amd64/kubectl"
sudo install -o root -g root -m 0755 kubectl /usr/local/bin/kubectl && rm kubectl

# kind
curl -Lo ./kind https://kind.sigs.k8s.io/dl/v0.24.0/kind-linux-amd64
sudo install -m 0755 kind /usr/local/bin/kind && rm kind

# Helm
curl -fsSL https://raw.githubusercontent.com/helm/helm/main/scripts/get-helm-3 | bash

# k6
sudo gpg -k
sudo gpg --no-default-keyring --keyring /usr/share/keyrings/k6-archive-keyring.gpg \
  --keyserver hkp://keyserver.ubuntu.com:80 --recv-keys C5AD17C747E3415A3642D57D77C6C491D6AC1D69
echo "deb [signed-by=/usr/share/keyrings/k6-archive-keyring.gpg] https://dl.k6.io/deb stable main" \
  | sudo tee /etc/apt/sources.list.d/k6.list
sudo apt-get update && sudo apt-get install -y k6
```

If any install link has changed, use the official page listed in the README for that tool.

**Check:** each of these prints a version number:
```bash
docker --version && kind --version && kubectl version --client && helm version --short && k6 version && python3 --version
```

Write these versions down: they go in Section 3.6 of the thesis.

---

## Step 3. Put the code in your repository

1. Unzip the project into the folder of your git repository (inside WSL, e.g. `~/projects/`).
2. Open the folder in VS Code (`File → Open Folder`).
3. Make the scripts executable:
   ```bash
   chmod +x scripts/*.sh harness/*.py analysis/*.py
   ```

**Check:** `ls` shows `README.md`, `services`, `k8s`, `chaos`, `workload`, `harness`, `analysis`,
`designs`, `scripts`.

You can commit and push now or after Step 5 (see Step 9).

---

## Step 4. Create the cluster and deploy

```bash
bash scripts/setup-cluster.sh
```

This takes 10–20 minutes the first time. It:
1. creates the Kubernetes cluster;
2. installs metrics-server (for autoscaling) and Chaos Mesh (for faults);
3. **builds the Java service** inside Docker (the longest step: Maven downloads its libraries);
4. deploys PostgreSQL, the four services, Kong and Prometheus.

**Check:** the script ends with "Testbed is up." Then:
```bash
kubectl -n apm get pods
```
shows `postgres`, `ingest`, `triage`, `alert`, `notification`, `kong` and `prometheus`, all
`Running` with `1/1` ready.

**If the Docker build fails**, the error names a file and line, for example
`[ERROR] .../ResilientClient.java:[120,45] cannot find symbol`. Copy the whole error block and fix it
or ask for help with that exact message. After fixing, re-run `bash scripts/setup-cluster.sh`;
finished steps are skipped or repeated safely.

**If a pod is not Running**, see what went wrong with:
```bash
kubectl -n apm describe pod <pod-name>
kubectl -n apm logs <pod-name>
```

---

## Step 5. Smoke test

```bash
bash scripts/smoke-test.sh
```

**Check:** you see
```
{"outcome":"ok","cls":"routine"}
{"outcome":"ok","cls":"critical"}
```
and the current resilience settings of Ingest. Open http://localhost:9090 in a browser, type
`apm_resilience_cb_state` in the query box and click **Execute**: you should see one line per service.

The testbed now works end to end.

---

## Step 6. Find the sustainable load L* (Equation 3.5)

```bash
python3 harness/run_experiment.py capacity --rates 10,20,30,40,60,80,100
```

Each rate takes about 4 minutes. The command stops at the first rate where Y falls below 0.95 and
saves L* in `results/capacity.json`.

**Check:** the last line reads `Sustainable load L* = <number> req/s`.
- If even 10 req/s fails, try `--rates 2,4,6,8`.
- If 100 req/s still passes, try `--rates 100,150,200,250`.

---

## Step 7. Pilot runs (about 10 minutes)

Two shortened screening runs check the whole pipeline: configure → redeploy → workload → fault →
export → analysis.

```bash
python3 harness/run_experiment.py run designs/screening.csv --time-scale 0.2 --only SCR-001 SCR-002
python3 analysis/performability.py results/screening
```

**Check:** the analysis prints a line per run such as
`SCR-001: Y=0.9612 MTTR=25.0 MTTD=5.0`, and `results/screening/summary.csv` exists.
Open `results/screening/SCR-001/reward_rate.csv` to see r(t) fall during the fault and recover.

Then delete the pilot results so they do not mix with the real runs:
```bash
rm -rf results/screening
```

---

## Step 8. Run the experiments

Before long runs: plug in the charger, **turn off sleep** in your power settings, and close heavy
programs. If a run is interrupted (power cut, sleep), run the same command again: completed runs
are skipped.

```bash
# Screening: 80 runs, about 20 hours
python3 harness/run_experiment.py run designs/screening.csv
python3 analysis/performability.py results/screening
Rscript analysis/anova.R results/screening/summary.csv screening
```

Use the screening results to decide which settings to fix in the full factorial (for example, if
retries had no significant effect, fix them at 1), then regenerate and run:

```bash
python3 harness/make_design.py factorial --reps 10 --seed 2027 --out designs/factorial.csv --fix retries=1
python3 harness/run_experiment.py run designs/factorial.csv        # about 5 days
python3 harness/run_experiment.py run designs/retry.csv            # about 10 hours
```

You can split long experiments over several sessions with `--only`, or simply stop with `Ctrl+C`
and re-run later.

---

## Step 9. Commit and push

Results are large and are excluded from Git by `.gitignore`; back them up separately (external
drive or cloud storage).

```bash
git add .
git commit -m "Phase 1 testbed: services, cluster configuration, fault injection, workload, harness and analysis"
git push
```

---

## Useful commands

| Task | Command |
|---|---|
| See all pods | `kubectl -n apm get pods` |
| Logs of a service | `kubectl -n apm logs deploy/ingest` |
| Current resilience settings | `kubectl -n apm exec deploy/ingest -- wget -qO- http://localhost:8080/admin/config` |
| Rebuild after changing Java code | `docker build -t apm-service:0.1.0 services/apm-service && kind load docker-image apm-service:0.1.0 --name apm && kubectl -n apm rollout restart deploy` |
| Stop the cluster (keeps nothing) | `bash scripts/teardown.sh` |
| Start again from scratch | `bash scripts/setup-cluster.sh` |
| Print what a run would do, without doing it | `python3 harness/run_experiment.py run designs/screening.csv --dry-run --lstar 40 --only SCR-001` |
