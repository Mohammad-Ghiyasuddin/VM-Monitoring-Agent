#!/usr/bin/env python3
"""
GCP Project Health Agent (Python)
---------------------------------
Reports:
- Project-wide average CPU utilization (last 10 minutes)
- Project-wide average Memory utilization (last 10 minutes) — requires Ops Agent
- Count of RUNNING VMs (and optional per-instance breakdown)

Auth: Uses Application Default Credentials (ADC).
      Point GOOGLE_APPLICATION_CREDENTIALS to your service-account JSON,
      or run `gcloud auth application-default login`.

Usage:
  python main.py --project <PROJECT_ID> [--per-instance]
"""
import argparse
import datetime as dt
from typing import Dict, List, Tuple

from google.cloud import monitoring_v3
from google.api_core import exceptions as gax_exceptions
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

ALIGN_SECONDS = 600  # 10 minutes

def _now_interval(seconds: int = ALIGN_SECONDS) -> Tuple[dt.datetime, dt.datetime]:
    now = dt.datetime.utcnow().replace(tzinfo=dt.timezone.utc)
    start = now - dt.timedelta(seconds=seconds)
    return start, now

def _ts_request_common(project_id: str, metric_type: str) -> monitoring_v3.ListTimeSeriesRequest:
    start, end = _now_interval()
    interval = monitoring_v3.TimeInterval({
        "start_time": {"seconds": int(start.timestamp())},
        "end_time": {"seconds": int(end.timestamp())},
    })
    aggregation = monitoring_v3.Aggregation({
        "alignment_period": {"seconds": ALIGN_SECONDS},
        "per_series_aligner": monitoring_v3.Aggregation.Aligner.ALIGN_MEAN,
        "cross_series_reducer": monitoring_v3.Aggregation.Reducer.REDUCE_MEAN,
    })
    flt = (
        f'metric.type = "{metric_type}" '
        f'AND resource.type = "gce_instance"'
    )
    req = monitoring_v3.ListTimeSeriesRequest(
        name=f"projects/{project_id}",
        filter=flt,
        interval=interval,
        view=monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
        aggregation=aggregation,
    )
    return req

def get_project_cpu_avg(project_id: str) -> float:
    client = monitoring_v3.MetricServiceClient()
    req = _ts_request_common(project_id, "compute.googleapis.com/instance/cpu/utilization")
    series = list(client.list_time_series(request=req))
    if not series:
        return float("nan")
    for ts in series:
        if ts.points:
            return ts.points[0].value.double_value
    return float("nan")

def get_project_mem_avg(project_id: str) -> float:
    client = monitoring_v3.MetricServiceClient()
    req = _ts_request_common(project_id, "agent.googleapis.com/memory/percent_used")
    series = list(client.list_time_series(request=req))
    if not series:
        return float("nan")
    for ts in series:
        if ts.points:
            return ts.points[0].value.double_value
    return float("nan")

def list_running_vms(project_id: str) -> Tuple[int, List[Dict]]:
    compute = build("compute", "v1", cache_discovery=False)
    req = compute.instances().aggregatedList(project=project_id)
    result = []
    while req is not None:
        resp = req.execute()
        for zone, data in resp.get("items", {}).items():
            for inst in data.get("instances", []) if data.get("instances") else []:
                if inst.get("status") == "RUNNING":
                    result.append({
                        "name": inst.get("name"),
                        "zone": inst.get("zone", "").split("/")[-1],
                        "machineType": inst.get("machineType", "").split("/")[-1],
                        "id": inst.get("id"),
                    })
        req = compute.instances().aggregatedList_next(previous_request=req, previous_response=resp)
    return len(result), result

def get_per_instance_breakdown(project_id: str) -> List[Dict]:
    start, end = _now_interval()
    interval = monitoring_v3.TimeInterval({
        "start_time": {"seconds": int(start.timestamp())},
        "end_time": {"seconds": int(end.timestamp())},
    })
    agg = monitoring_v3.Aggregation({
        "alignment_period": {"seconds": ALIGN_SECONDS},
        "per_series_aligner": monitoring_v3.Aggregation.Aligner.ALIGN_MEAN,
    })
    client = monitoring_v3.MetricServiceClient()

    def fetch(metric_type: str) -> Dict[Tuple[str, str], float]:
        flt = (
            f'metric.type = "{metric_type}" '
            f'AND resource.type = "gce_instance"'
        )
        req = monitoring_v3.ListTimeSeriesRequest(
            name=f"projects/{project_id}",
            filter=flt,
            interval=interval,
            view=monitoring_v3.ListTimeSeriesRequest.TimeSeriesView.FULL,
            aggregation=agg,
        )
        vals = {}
        for ts in client.list_time_series(request=req):
            labels = ts.resource.labels
            inst = labels.get("instance_id", "")
            zone = labels.get("zone", "")
            key = (inst, zone)
            if ts.points:
                vals[key] = ts.points[0].value.double_value
        return vals

    cpu = fetch("compute.googleapis.com/instance/cpu/utilization")
    mem = fetch("agent.googleapis.com/memory/percent_used")

    compute = build("compute", "v1", cache_discovery=False)
    name_map = {}
    req = compute.instances().aggregatedList(project=project_id)
    while req is not None:
        resp = req.execute()
        for _, data in resp.get("items", {}).items():
            for inst in data.get("instances", []) if data.get("instances") else []:
                name_map[inst.get("id")] = (inst.get("name"), inst.get("zone", "").split("/")[-1])
        req = compute.instances().aggregatedList_next(previous_request=req, previous_response=resp)

    rows = []
    for (inst_id, zone), cpu_val in cpu.items():
        name, _zone = name_map.get(inst_id, (inst_id, zone))
        rows.append({
            "instance": name,
            "zone": zone,
            "cpu_utilization_pct": round(cpu_val * 100.0, 2),
            "memory_used_pct": round(mem.get((inst_id, zone), float("nan")), 2),
        })
    return rows

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, help="GCP Project ID")
    parser.add_argument("--per-instance", action="store_true", help="Show per-instance breakdown")
    args = parser.parse_args()

    project_id = args.project

    try:
        cpu_avg = get_project_cpu_avg(project_id)
    except gax_exceptions.GoogleAPICallError as e:
        print(f"[!] CPU query failed: {e}")
        cpu_avg = float("nan")

    try:
        mem_avg = get_project_mem_avg(project_id)
    except gax_exceptions.GoogleAPICallError as e:
        print(f"[!] Memory query failed: {e}")
        mem_avg = float("nan")

    try:
        vm_count, vms = list_running_vms(project_id)
    except HttpError as e:
        print(f"[!] VM list failed: {e}")
        vm_count, vms = 0, []

    print("\n=== GCP Project Health (last 10 minutes) ===")
    print(f"Project: {project_id}")
    print(f"Average CPU Utilization: {('%.2f%%' % (cpu_avg*100)) if cpu_avg==cpu_avg else 'N/A'}")
    print(f"Average Memory Used: {('%.2f%%' % (mem_avg)) if mem_avg==mem_avg else 'N/A'}")
    print(f"RUNNING VMs: {vm_count}")
    if vm_count and not args.per_instance:
        sample = ', '.join(sorted({vm['zone'] for vm in vms}))
        print(f"Zones with RUNNING VMs: {sample}")

    if args.per_instance:
        print("\n-- Per-instance (avg of last 10m) --")
        rows = get_per_instance_breakdown(project_id)
        if not rows:
            print("No per-instance metrics found (ensure Ops Agent is installed for memory).")
        else:
            print(f"{'INSTANCE':32} {'ZONE':15} {'CPU%':>8} {'MEM%':>8}")
            for r in sorted(rows, key=lambda x: (x['zone'], x['instance'])):
                print(f"{r['instance'][:32]:32} {r['zone'][:15]:15} {r['cpu_utilization_pct']:8.2f} {r['memory_used_pct']:8.2f}")

if __name__ == "__main__":
    main()
