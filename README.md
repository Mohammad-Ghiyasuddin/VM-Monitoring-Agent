# GCP Project Health Agent (Python)

Reports for a single GCP project:
- Average CPU utilization across all GCE instances (last 10 minutes)
- Average Memory used % across all GCE instances (last 10 minutes) — requires Ops Agent
- Number of RUNNING VMs (and optional per-instance breakdown)

## Prereqs

1. Enable APIs in your project:
   - Compute Engine API
   - Cloud Monitoring API

2. Service Account (recommended for servers/CI):
   - Create a service account and download its JSON key.
   - Grant roles:
     - roles/compute.viewer
     - roles/monitoring.viewer
   - Export creds:
     export GOOGLE_APPLICATION_CREDENTIALS="/path/to/sa.json"

   Or use your user creds locally:
     gcloud auth application-default login

3. (Recommended) Install Ops Agent on your VMs for memory metrics.

## Install
  python3 -m venv .venv
  source .venv/bin/activate
  pip install -r requirements.txt

## Run
  python main.py --project <PROJECT_ID>
  python main.py --project <PROJECT_ID> --per-instance

Notes:
- If memory shows N/A, install Ops Agent.
- You can change the 10-minute window by editing ALIGN_SECONDS in main.py.
