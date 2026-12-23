---
title: "OOM Memory Troubleshooting"
type: knowledge
status: active
updated: 2026-12-23
aliases: [oom killer, out of memory, 메모리 부족, 램 부족]
tags: [linux, docker, memory, oom, troubleshooting]
summary: "How to diagnose Linux and Docker OOM kills, inspect cgroup limits, and prevent runaway worker RAM usage."
---

# OOM Memory Troubleshooting

Related: [[work-logs/00_INDEX|Work Log Index]] · [[moc/00_MOC_Runbooks|Runbooks MOC]] · [[knowledge/docker-networking-guide|Docker Networking Guide]] · [[work-logs/projects/sample-api|Sample API]]

## Quick Diagnosis

When a container or process disappears suddenly with exit code `137` (`128 + SIGKILL`), check whether the Linux Out-Of-Memory (OOM) killer terminated it.

```bash
dmesg -T | grep -iE 'killed process|out of memory'
docker inspect <container> --format '{{.State.OOMKilled}} {{.State.ExitCode}}'
```

If `State.OOMKilled` is `true`, the process exceeded its container memory limit (`--memory`) or the host exhausted available RAM and swap.

## Common Root Causes

### Worker Over-Provisioning

Pre-forking web servers (Gunicorn, Uvicorn, Celery) multiply resident memory by the number of worker processes. Measure per-worker RSS after warm-up before sizing `--workers`:

```bash
ps -eo pid,rss,comm --sort=-rss | head -n 15
```

### Unbounded In-Memory Caches

Python dictionaries or `lru_cache` decorators without `maxsize` grow steadily on high-cardinality inputs. Prefer Redis or bounded caches with explicit eviction policies (`allkeys-lru`).

## Prevention Checklist

- Set explicit container `--memory` limits and alert at 80% utilization.
- Pin worker concurrency based on measured peak RSS plus 25% headroom.
- Stream large files in chunks instead of loading entire payloads into memory.
- Keep a small swap buffer on single-node dev machines to soften transient spikes.
