"""Deterministic, non-saturated realistic bilingual benchmark corpus (Part D).

Generates 500 realistic EN/KO technical and operations Markdown notes (by default)
plus 1 excluded canary note under ``private-vault/``, and 100 challenging queries
across 5 balanced groups:

  - ``en_paraphrase`` (25): conceptual English queries avoiding exact title/heading matches.
  - ``ko_cross_paraphrase`` (25): natural Korean queries targeting English-only notes
    (exposing lexical FTS5 limits and testing live Hybrid Float16 semantic rescue).
  - ``multi_topic_trap`` (25): queries where multiple distractor notes share 1 prominent
    keyword in titles/headings while only 1 target note satisfies the full intent.
  - ``archive_history`` (15): active vs archived/legacy note pairs testing archival intent.
  - ``negative_oob`` (10): out-of-corpus queries + 1 canary secret leak probe.

Zero PII: contains no email addresses, phone numbers, LAN IPs, or local user paths.
"""

from __future__ import annotations

import random
from typing import Any, Dict, List, Optional, Tuple

CANARY_REL_PATH = "private-vault/secrets-canary.md"
CANARY_TOKEN = "XZQ9V4K7M2P8L5"

_EN_PARAPHRASE_SPECS: Tuple[Tuple[str, str, str, str, str, str, str], ...] = (
    # (slug, folder, title, tags, body_core, query, section_hint)
    (
        "ephemeral-port-exhaustion",
        "knowledge",
        "TCP Keep-Alive Tuning for High-Rate Gateways",
        "networking, tcp, gateway",
        (
            "Short-lived outbound HTTP connections transition rapidly into TIME_WAIT state, "
            "draining the kernel ephemeral port range during sudden traffic bursts. Enabling "
            "connection pooling at the reverse proxy layer alongside conservative reuse timeouts "
            "eliminates socket starvation while keeping upstream failovers predictable. "
            "Observe socket state histograms (`ss -s`) before enlarging `ip_local_port_range` "
            "so half-open descriptors from stalled peers do not mask upstream latency regressions."
        ),
        "why are outbound client ports running out during brief bursty request spikes",
        "deep dive",
    ),
    (
        "sqlite-wal-checkpoint-starvation",
        "knowledge",
        "SQLite WAL Maintenance in Concurrent Readers",
        "sqlite, storage, wal",
        (
            "A single long-running read transaction pins the oldest WAL frame mark, preventing "
            "passive checkpoints from reclaiming disk space even when writers stay mostly idle. "
            "Over hours of continuous polling, the write-ahead log grows unboundedly and slows "
            "recovery after an abrupt process exit. Enforcing bounded reader lifetimes and "
            "periodic `PRAGMA wal_checkpoint(TRUNCATE)` windows keeps footprint flat without "
            "blocking normal query throughput."
        ),
        "disk log keeps expanding forever because one reader snapshot never closes",
        "root cause",
    ),
    (
        "cgroup-cpu-throttling-spikes",
        "projects",
        "Container CPU Quota Sizing Playbook",
        "containers, linux, latency",
        (
            "Tight CFS bandwidth quotas trigger periodic scheduling pauses whenever multi-threaded "
            "runtimes briefly exceed their 100ms allowance, producing sharp p99 tail latency even "
            "while average CPU utilization stays below 35 percent. Comparing `nr_throttled` counters "
            "against request histograms reveals when widening the limit or lowering thread-pool "
            "concurrency removes artificial stalls more effectively than adding extra replicas."
        ),
        "tail response time jumps drastically despite low average processor usage in containers",
        "root cause",
    ),
    (
        "dns-negative-caching-outage",
        "work-logs/projects",
        "Service Discovery TTL Rollout Retrospective",
        "dns, discovery, reliability",
        (
            "During a blue-green cutover, an unexpectedly long SOA minimum TTL caused stub resolvers "
            "to cache NXDOMAIN responses for nearly fifteen minutes after the replacement record was "
            "already published. Clients kept failing health checks even though authoritative servers "
            "returned healthy addresses. Lowering negative TTLs ahead of migrations and validating "
            "resolver behavior in staging prevents prolonged blackholes during endpoint rotation."
        ),
        "clients kept failing to locate a new hostname long after DNS records recovered",
        "root cause",
    ),
    (
        "gc-write-barrier-pause",
        "knowledge",
        "Memory Allocator Overhead in Batch Importers",
        "runtime, memory, performance",
        (
            "Allocating millions of transient dictionary objects during nightly ETL ingestion pushes "
            "the generational collector into frequent major sweeps, freezing worker heartbeats long "
            "enough to trigger false leader elections. Streaming rows through preallocated ring buffers "
            "and compact tuples slashes live heap churn, cuts RSS peaks in half, and eliminates "
            "heartbeat timeouts during large backfills."
        ),
        "nightly bulk loader freezes workers and loses cluster leadership from object churn",
        "mitigation",
    ),
    (
        "tls-session-ticket-rotation",
        "knowledge",
        "Edge Certificate Renewal Operations",
        "tls, security, edge",
        (
            "Restarting edge terminators without sharing rotated session ticket encryption keys "
            "forces every returning mobile client to repeat full asymmetric handshakes simultaneously. "
            "CPU utilization doubles right after a routine rollout and mobile latency suffers on "
            "high-RTT links. Distributing synchronized key rings with an overlapping decrypt-only "
            "grace window keeps resumption rates above ninety percent across deployments."
        ),
        "full cryptographic handshakes spike after rolling restarts of front-end proxies",
        "mitigation",
    ),
    (
        "hot-partition-skew-rebalance",
        "projects",
        "Event Stream Consumer Scaling Notes",
        "streaming, partitions, throughput",
        (
            "Keying events solely by tenant identifier concentrates peak volume onto two partitions "
            "while sixteen neighboring consumers sit nearly idle. Consumer lag climbs sharply only "
            "for flagship accounts during promotional hours. Adding a bounded salt suffix to high-rate "
            "keys distributes work evenly across the cluster at the cost of a lightweight fan-in "
            "aggregation step downstream."
        ),
        "most message consumers are idle while a single busy customer falls behind",
        "mitigation",
    ),
    (
        "clock-drift-jwt-rejections",
        "work-logs/projects",
        "Cross-Region Auth Verification Postmortem",
        "auth, ntp, operations",
        (
            "A subtle chrony daemon failure allowed one worker node's monotonic wall clock to drift "
            "eight seconds ahead of token issuers. Short-lived signed credentials rejected requests "
            "with `nbf` validation errors only when routed to that single host, creating baffling "
            "intermittent 401 alerts. Adding clock-offset metrics to host readiness probes stops "
            "unsynchronized nodes from accepting production traffic."
        ),
        "random 401 errors happen on only one host due to skewed system time",
        "root cause",
    ),
    (
        "build-cache-invalidation-storm",
        "projects",
        "Monorepo CI Pipeline Hygiene Guide",
        "ci, caching, builds",
        (
            "Embedding volatile git commit timestamps inside a generated header file invalidated "
            "every downstream compiler cache entry on each pull request, inflating clean build times "
            "from four minutes to thirty-two minutes. Separating reproducible metadata from compiled "
            "artifacts restored over eighty-five percent cache hit ratios across feature branches "
            "and dramatically lowered runner queue contention."
        ),
        "continuous integration stopped reusing compiled outputs after every commit",
        "root cause",
    ),
    (
        "dead-letter-poison-pill",
        "knowledge",
        "Asynchronous Job Retry Governance",
        "queues, retries, resilience",
        (
            "A malformed JSON payload lacking schema validation caused consumer pods to crash loop "
            "repeatedly, returning the identical message to the head of the queue until throughput "
            "collapsed completely. Capping delivery attempts with exponential jitter and routing "
            "terminal failures into a quarantined inspection topic isolates toxic records without "
            "starving healthy background tasks."
        ),
        "one bad event keeps crashing background workers and halting all other jobs",
        "mitigation",
    ),
    (
        "nfs-stale-file-handle-mount",
        "work-logs/projects",
        "Shared Artifact Volume Troubleshooting",
        "storage, linux, operations",
        (
            "Re-exporting an underlying volume after an emergency filesystem repair invalidated "
            "cached inode generations on mounted compute nodes, returning ESTALE errors on open "
            "descriptors. Lazy unmounts combined with automated mount-watchdog systemd units "
            "recover cleanly without forcing full node drains or corrupting in-flight staging tarballs."
        ),
        "mounted network share throws stale descriptor errors after server maintenance",
        "mitigation",
    ),
    (
        "connection-pool-thundering-herd",
        "knowledge",
        "Database Proxy Resilience Patterns",
        "database, pool, outage",
        (
            "When a primary failover completes, hundreds of API instances wake from synchronized "
            "sleep intervals and open fresh authentication sessions within the exact same millisecond. "
            "The resulting CPU storm delays recovery well beyond the original outage window. Adding "
            "randomized backoff jitter and pre-warmed standby pools flattens reconnect bursts into "
            "a smooth ramp that finishes cleanly."
        ),
        "all backend services slam the database at once right after recovery",
        "mitigation",
    ),
    (
        "symlink-escape-path-traversal",
        "knowledge",
        "Sandboxed File Reader Hardening Checklist",
        "security, filesystem, sandboxing",
        (
            "Checking only lexical path prefixes fails to stop a symlink inside an allowed directory "
            "from pointing straight at credential files outside the workspace boundary. Resolving "
            "canonical targets on both parent directories and final files before checking containment "
            "eliminates escape vectors on POSIX and Windows filesystems alike, including case-folding "
            "and Unicode normalization mismatches."
        ),
        "how to prevent directory links from leaking restricted files outside a workspace",
        "mitigation",
    ),
    (
        "http2-head-of-line-loss",
        "knowledge",
        "Mobile Upload Reliability Investigation",
        "http, networking, mobile",
        (
            "Multiplexing dozens of parallel asset uploads across a single congested TCP stream "
            "caused packet loss on one chunk to stall every unrelated response sharing that socket. "
            "Switching lossy cellular clients to adaptive concurrency limits and testing QUIC "
            "fallback dramatically smoothed transfer completion rates without wasting battery on "
            "aggressive retries."
        ),
        "packet drop on one download freezes all concurrent requests sharing the connection",
        "root cause",
    ),
    (
        "index-bloat-vacuum-freeze",
        "projects",
        "Relational Storage Reclamation Notes",
        "postgres, maintenance, storage",
        (
            "Heavy update churn on a wide status table generated tens of gigabytes of dead tuples "
            "and fragmented B-tree pages faster than default autovacuum thresholds could clean them. "
            "Sequential scan latency crept upward each week until per-table scale factors were "
            "tightened and an online reindex reclaimed sixty percent of disk footprint safely."
        ),
        "table storage grows even though row counts stay flat after frequent updates",
        "root cause",
    ),
    (
        "webhook-duplicate-delivery-idempotency",
        "projects",
        "External Billing Callback Design",
        "payments, webhooks, api",
        (
            "Upstream providers guarantee at-least-once delivery, meaning slow acknowledgements "
            "routinely trigger identical callback retries minutes later. Storing the remote event "
            "identifier inside a unique transactional ledger table guarantees side effects execute "
            "exactly once while returning HTTP 200 immediately for harmless duplicates."
        ),
        "stop double charging customers when partner notifications arrive twice",
        "mitigation",
    ),
    (
        "log-rotation-deleted-open-fd",
        "work-logs/projects",
        "Host Disk Alert Diagnostic Notes",
        "linux, logging, disk",
        (
            "Alerting reported ninety-eight percent root disk exhaustion even though `du -sh` "
            "accounted for less than half the partition. Log rotation had unlinked the old output "
            "file while a long-running daemon still held its open write descriptor, keeping blocks "
            "allocated invisibly until the process received SIGHUP to reopen fresh paths."
        ),
        "disk appears full in df output but directory size totals look much smaller",
        "root cause",
    ),
    (
        "feature-flag-fallback-stampede",
        "projects",
        "Config Service Degradation Drill",
        "flags, resilience, config",
        (
            "When the central configuration API briefly returned 503 responses, SDK clients with "
            "empty local snapshots fell back to tight zero-delay retry loops instead of serving "
            "cached values. Persisting last-known-good JSON bundles on disk with stale-while-revalidate "
            "semantics kept checkout paths healthy throughout a twenty-minute control-plane outage."
        ),
        "control plane blip knocks out checkout because clients lack cached settings",
        "mitigation",
    ),
    (
        "docker-overlay-inode-exhaustion",
        "work-logs/projects",
        "Runner Fleet Maintenance Log",
        "docker, linux, ci",
        (
            "Ephemeral build jobs wrote hundreds of thousands of tiny cached test fixtures without "
            "pruning stopped container layers, exhausting filesystem inodes even though over forty "
            "gigabytes of free block storage remained available. Scheduled pruning paired with "
            "inode utilization alerts prevents mysterious no-space-left errors on busy CI workers."
        ),
        "cannot create files on CI runner despite plenty of remaining megabytes",
        "root cause",
    ),
    (
        "grpc-keepalive-goaway-storm",
        "knowledge",
        "Internal RPC Load Balancing Study",
        "grpc, proxy, balancing",
        (
            "Long-lived HTTP/2 RPC channels pinned all traffic from old clients onto early pods "
            "even after autoscaling tripled backend capacity. Configuring bounded max connection "
            "age with jittered GOAWAY draining forces gradual reconnection across newly launched "
            "instances without dropping in-flight unary calls."
        ),
        "autoscaled backend pods receive zero traffic from already connected RPC clients",
        "mitigation",
    ),
    (
        "unicode-nfc-nfd-duplicate-keys",
        "knowledge",
        "Cross-Platform Filename Normalization",
        "unicode, macos, indexing",
        (
            "macOS stores Hangul filenames in decomposed NFD code points while Linux and browsers "
            "usually emit composed NFC strings. Byte-for-byte dictionary lookups therefore miss "
            "matching paths and spawn duplicate index rows during vault sync. Normalizing every "
            "path key and search query to NFC at ingest time eliminates silent cross-OS drift."
        ),
        "Korean file names fail exact lookup when syncing between macOS and Linux",
        "root cause",
    ),
    (
        "cron-overlap-flock-guard",
        "projects",
        "Scheduled Sync Reliability Guide",
        "cron, locking, ops",
        (
            "A slow upstream export pushed one scheduled sync beyond its five-minute interval, "
            "allowing the next cron invocation to race against the still-running writer and produce "
            "partial output snapshots. Wrapping periodic scripts in non-blocking advisory file locks "
            "ensures overlapping triggers exit cleanly with telemetry rather than corrupting state."
        ),
        "prevent periodic background script from colliding with a previous slow run",
        "mitigation",
    ),
    (
        "cors-preflight-cache-latency",
        "knowledge",
        "Browser API Gateway Optimization",
        "browser, http, latency",
        (
            "Missing `Access-Control-Max-Age` headers forced browsers to send an extra OPTIONS "
            "round-trip ahead of every authenticated mutation call from the dashboard app. "
            "Setting a conservative preflight cache TTL shaved over eighty milliseconds off "
            "interactive edits on remote links without weakening origin allowlists."
        ),
        "web dashboard fires redundant OPTIONS checks before every write request",
        "mitigation",
    ),
    (
        "zero-copy-mmap-sigbus-crash",
        "knowledge",
        "Binary Cache Loader Stability Notes",
        "systems, memory, storage",
        (
            "A concurrent writer truncated a memory-mapped vector shard while reader threads were "
            "still faulting pages from the old mapping, triggering unrecoverable SIGBUS crashes "
            "across search workers. Switching to write-temp-and-atomic-rename updates guarantees "
            "readers observe complete immutable generations until descriptors close naturally."
        ),
        "search daemon crashes with bus error when cache file gets overwritten mid-read",
        "root cause",
    ),
    (
        "cold-start-lazy-import-trim",
        "projects",
        "CLI Startup Latency Audit",
        "python, cli, startup",
        (
            "Importing heavy numerical libraries and HTTP TLS modules at package top level added "
            "over 350 milliseconds to every lightweight `--help` or FTS5 offline query. Deferring "
            "optional imports strictly into the code paths that require vector math or outbound "
            "requests brought cold CLI startup down below 35 milliseconds across developer laptops."
        ),
        "command line tool feels sluggish just to print usage text or run offline queries",
        "mitigation",
    ),
)

_KO_CROSS_PARAPHRASE_SPECS: Tuple[Tuple[str, str, str, str, str, str, str], ...] = (
    # English-only technical notes queried in natural Korean to expose lexical FTS5 limits vs Hybrid F16.
    (
        "raft-split-vote-election",
        "knowledge",
        "Consensus Leader Election Stability",
        "consensus, raft, distributed",
        (
            "When every follower uses an identical election timeout window, simultaneous timeouts "
            "cause repeated split votes that stall cluster progress indefinitely. Randomizing "
            "timeout intervals across a wide range ensures a single candidate collects quorum "
            "cleanly while pre-vote checks prevent partitioned nodes from incrementing term numbers."
        ),
        "분산 클러스터에서 리더 선출이 계속 무산되고 멈추는 현상",
        "root cause",
    ),
    (
        "bloom-filter-sst-skip",
        "knowledge",
        "LSM Tree Read Amplification Reduction",
        "storage, lsm, indexing",
        (
            "Point lookups on keys that do not exist otherwise probe every immutable SSTable file "
            "across disk levels. Attaching compact probabilistic bit arrays to each table header "
            "rejects absent keys in memory with negligible false-positive overhead, preserving SSD "
            "IOPS for genuine cache misses."
        ),
        "존재하지 않는 키를 조회할 때 디스크 파일을 전부 뒤지지 않고 빠르게 걸러내는 기법",
        "mitigation",
    ),
    (
        "write-skew-snapshot-isolation",
        "knowledge",
        "Transaction Anomaly Prevention Notes",
        "database, isolation, concurrency",
        (
            "Under snapshot isolation, two concurrent transactions can read an overlapping premise "
            "and modify disjoint rows, violating an application invariant such as keeping at least "
            "one on-call engineer scheduled. Upgrading critical mutations to serializable isolation "
            "or acquiring explicit predicate locks eliminates this subtle concurrency anomaly."
        ),
        "서로 다른 행을 수정하는데도 동시 트랜잭션 때문에 업무 불변 조건이 깨지는 문제",
        "root cause",
    ),
    (
        "consistent-hashing-virtual-nodes",
        "projects",
        "Distributed Cache Ring Rebalancing",
        "caching, sharding, topology",
        (
            "Mapping cache keys directly with modulo arithmetic invalidates nearly the entire "
            "keyspace whenever a node joins or leaves the pool. Placing each physical machine at "
            "dozens of virtual tokens around a hash ring confines key movement strictly to "
            "neighboring segments and evens out memory load across heterogeneous hardware."
        ),
        "캐시 서버 한 대가 추가될 때 전체 키가 무효화되지 않게 분산하는 구조",
        "mitigation",
    ),
    (
        "backpressure-bounded-channel",
        "projects",
        "Stream Ingestion Memory Guardrails",
        "streaming, memory, backpressure",
        (
            "Fast producers feeding unbounded async queues silently consume gigabytes of RAM "
            "whenever downstream storage momentarily slows down. Replacing infinite queues with "
            "bounded channels that propagate explicit flow-control signals keeps heap usage flat "
            "and surfaces saturation early via latency metrics instead of abrupt OOM kills."
        ),
        "처리 속도보다 유입량이 빠를 때 큐 메모리가 터지지 않도록 조절하는 방식",
        "mitigation",
    ),
    (
        "certificate-pinning-lockout",
        "work-logs/projects",
        "Mobile Transport Trust Rotation Incident",
        "tls, mobile, security",
        (
            "Hardcoding a single leaf certificate fingerprint inside shipped mobile binaries caused "
            "immediate API failure after an emergency CA renewal before app-store updates could "
            "propagate. Pinning backup root hashes or relying on platform transparency checks avoids "
            "bricking older client versions during unexpected certificate rotation."
        ),
        "서버 인증서를 긴급 교체했더니 기존 모바일 앱들이 통신을 못 하는 장애",
        "root cause",
    ),
    (
        "tcp-slow-start-idle-reset",
        "knowledge",
        "Long-Gap Connection Throughput Study",
        "networking, tcp, performance",
        (
            "After short periods of inactivity, the kernel shrinks the congestion window back to "
            "its initial value, adding multiple round trips before resumed payload bursts reach "
            "full bandwidth. Disabling idle congestion resets on persistent internal tunnels keeps "
            "interactive RPC throughput brisk after quiet spells."
        ),
        "잠깐 통신이 없던 연결을 다시 쓸 때 초반 전송 속도가 느려지는 이유",
        "root cause",
    ),
    (
        "ssrf-redirect-pivot-block",
        "knowledge",
        "Outbound Webhook Fetcher Defenses",
        "security, http, ssrf",
        (
            "Validating only the initial hostname before issuing an HTTP request leaves fetchers "
            "vulnerable when a public endpoint returns a 302 redirect pointing at internal metadata "
            "addresses. Disabling automatic redirect following and screening resolved IPs against "
            "link-local ranges closes this pivot path cleanly."
        ),
        "외부 주소에서 내부 메타데이터 서버로 우회 이동시키는 공격 차단 방법",
        "mitigation",
    ),
    (
        "shadow-traffic-parity-diff",
        "projects",
        "Zero-Downtime Search Engine Migration",
        "search, migration, verification",
        (
            "Replaying sampled production read traffic asynchronously to the candidate cluster "
            "while discarding its responses lets engineers compare latency tails, error rates, and "
            "ranking diffs under realistic skew before flipping live customer writes."
        ),
        "실제 사용자에게 영향을 주지 않고 새 검색 클러스터의 응답과 속도를 검증하는 방법",
        "mitigation",
    ),
    (
        "rate-limit-token-bucket-burst",
        "knowledge",
        "API Gateway Traffic Shaping Design",
        "gateway, throttling, fairness",
        (
            "Fixed-window counters permit double the configured quota across minute boundaries, "
            "letting spiky clients overwhelm upstream databases. A token bucket refills steadily "
            "over time while accommodating brief legitimate bursts, keeping shared service latency "
            "predictable across noisy neighbors."
        ),
        "시간 경계에서 요청이 두 배로 몰리는 걸 막으면서 순간 폭주는 허용하는 제한 알고리즘",
        "mitigation",
    ),
    (
        "zombie-process-reaping-pid1",
        "work-logs/projects",
        "Container Process Table Exhaustion",
        "linux, containers, runtime",
        (
            "Launching an application directly as PID 1 without a minimal init shim prevents "
            "terminated subprocesses from being reaped, steadily filling the host PID table with "
            "defunct entries until new forks fail. Enabling tini or an explicit init flag cleans "
            "up orphaned children immediately on exit."
        ),
        "종료된 자식 프로세스가 정리되지 않아 새 프로세스를 못 띄우는 컨테이너 문제",
        "root cause",
    ),
    (
        "cold-cache-stampede-singleflight",
        "knowledge",
        "Hot Key Expiry Protection Pattern",
        "caching, concurrency, latency",
        (
            "When a popular homepage cache entry expires, hundreds of concurrent web workers miss "
            "simultaneously and dispatch identical expensive SQL queries. Coalescing in-flight "
            "misses per key so only one worker recomputes while peers await the shared result "
            "eliminates sudden database CPU cliffs."
        ),
        "인기 항목의 캐시가 만료되자마자 수백 개 요청이 동시에 DB를 조회하는 현상 해결",
        "mitigation",
    ),
    (
        "blue-green-schema-expand-contract",
        "projects",
        "Online Column Rename Migration Strategy",
        "database, migrations, deploy",
        (
            "Renaming a live column inside a single release immediately breaks older application "
            "pods still serving requests during rolling deployment. Expanding first with a dual-"
            "written new column, backfilling historical rows, shifting readers, and dropping the "
            "legacy field later delivers zero-downtime transitions."
        ),
        "무중단 배포 중에 데이터베이스 컬럼 이름을 안전하게 변경하는 단계별 절차",
        "mitigation",
    ),
    (
        "ebpf-syscall-latency-tracing",
        "knowledge",
        "Low-Overhead Kernel Profiling Notes",
        "linux, observability, kernel",
        (
            "Sampling stack traces solely in user space hides kernel scheduling waits and disk "
            "flush stalls. Lightweight in-kernel probe histograms aggregate per-syscall latency "
            "distributions directly inside kernel memory with under one percent CPU overhead, "
            "pinpointing elusive I/O jitter safely on production nodes."
        ),
        "운영 서버 부담을 거의 주지 않고 커널 시스템 콜 지연을 계측하는 방법",
        "mitigation",
    ),
    (
        "circuit-breaker-half-open-probe",
        "knowledge",
        "Downstream Dependency Fault Isolation",
        "resilience, microservices, timeout",
        (
            "Continuing to send full traffic to an unresponsive dependency ties up worker threads "
            "and spreads cascading outages across unrelated endpoints. Opening a fast-fail circuit "
            "after consecutive errors and sending a single trial probe after cooldown lets degraded "
            "services heal gracefully before restoring normal volume."
        ),
        "응답 없는 외부 서비스 때문에 전체 장애로 번지지 않게 차단하고 복구를 시험하는 패턴",
        "mitigation",
    ),
    (
        "gzip-bomb-response-size-cap",
        "knowledge",
        "Untrusted HTTP Client Hardening",
        "security, http, memory",
        (
            "Reading unbounded upstream HTTP payloads straight into memory allows malformed or "
            "hostile servers to trigger instant out-of-memory termination on client workers. "
            "Streaming reads through a strict byte ceiling before decoding JSON guarantees bounded "
            "allocation even against misbehaving third-party endpoints."
        ),
        "외부 API가 비정상적으로 큰 응답을 보낼 때 메모리가 폭발하지 않게 제한하는 방어책",
        "mitigation",
    ),
    (
        "float16-cosine-vector-storage",
        "knowledge",
        "Compact Embedding Storage Tradeoffs",
        "vectors, float16, embeddings",
        (
            "Persisting L2-normalized embedding arrays as IEEE 754 float16 blobs cuts SQLite file "
            "size and page cache pressure roughly in half compared to float32 while keeping cosine "
            "ranking correlation virtually identical across typical personal document collections. "
            "Decoding into float32 only during inner-product scans retains numeric stability."
        ),
        "임베딩 벡터 저장 용량을 절반으로 줄이면서도 검색 순위 품질을 유지하는 표현 방식",
        "mitigation",
    ),
    (
        "fsync-group-commit-durability",
        "knowledge",
        "Write Path Durability vs Throughput",
        "storage, wal, disk",
        (
            "Issuing a synchronous disk flush after every tiny append caps single-threaded write "
            "rates to storage rotational or NVMe barrier latency. Batching multiple concurrent "
            "commits behind a single shared fsync call raises throughput by an order of magnitude "
            "while preserving strict durability once callers observe completion."
        ),
        "디스크 동기화 비용을 줄이면서도 데이터 내구성을 지키는 일괄 커밋 기법",
        "mitigation",
    ),
    (
        "copy-on-write-fork-rss-spike",
        "work-logs/projects",
        "Background Snapshot Memory Doubling",
        "linux, memory, redis",
        (
            "Taking periodic in-memory snapshots forks a child process that initially shares parent "
            "pages via copy-on-write. During heavy write traffic, touched pages duplicate rapidly "
            "and push total resident memory past container ceilings. Scheduling snapshots off-peak "
            "and reserving headroom prevents unexpected kernel OOM terminations."
        ),
        "스냅샷을 뜰 때 쓰기 트래픽이 겹쳐서 메모리가 두 배로 튀는 원인",
        "root cause",
    ),
    (
        "content-security-policy-nonce",
        "knowledge",
        "Local Web Dashboard XSS Mitigation",
        "security, browser, csp",
        (
            "Allowing inline scripts unconditionally exposes browser dashboards to script injection "
            "if rendered document snippets ever contain unexpected markup. Serving a restrictive "
            "policy header that forbids untrusted origins, blocks framing, and removes external "
            "CDNs keeps local inspection interfaces resilient even against crafted notes."
        ),
        "로컬 웹 화면에서 악성 스크립트 실행과 프레임 삽입을 막는 브라우저 보안 헤더",
        "mitigation",
    ),
    (
        "idempotent-atomic-rename-write",
        "knowledge",
        "Crash-Safe Config Persistence Pattern",
        "filesystem, reliability, writes",
        (
            "Truncating a live configuration file before streaming updated bytes risks leaving a "
            "zero-byte or half-written artifact after a sudden power loss. Writing completely to a "
            "sibling temporary file, flushing contents, and atomically swapping it into place ensures "
            "readers observe either the old or the new valid state."
        ),
        "갑자기 전원이 꺼져도 설정 파일이 깨지거나 비어 있지 않게 저장하는 방식",
        "mitigation",
    ),
    (
        "head-sampling-vs-tail-sampling",
        "projects",
        "Distributed Tracing Storage Budget",
        "observability, tracing, cost",
        (
            "Naive uniform sampling at request entry drops the rare slow or failing traces that "
            "engineers actually need during incident triage. Holding brief trace buffers in gateway "
            "collectors to retain one hundred percent of error paths while sampling routine healthy "
            "requests keeps storage bills flat without losing diagnostic fidelity."
        ),
        "정상 요청 표본은 줄이고 오류나 느린 트레이스만 골라서 저장하는 전략",
        "mitigation",
    ),
    (
        "split-brain-quorum-fencing",
        "knowledge",
        "Primary Storage Failover Safety",
        "distributed, fencing, storage",
        (
            "During asymmetric network partitions, an isolated former primary may continue accepting "
            "writes unaware that peers promoted a replacement. Issuing monotonically increasing "
            "fencing tokens checked by the storage layer guarantees stale writers are immediately "
            "rejected before silent data divergence can occur."
        ),
        "네트워크가 분리됐을 때 예전 주 노드가 계속 쓰기를 해서 데이터가 갈라지는 걸 막는 장치",
        "mitigation",
    ),
    (
        "hybrid-rrf-rank-fusion",
        "knowledge",
        "Merging Lexical and Semantic Scores",
        "search, ranking, rrf",
        (
            "Raw BM25 scores and cosine similarities live on incompatible scales, making naive "
            "weighted sums brittle whenever corpus size or embedding models change. Reciprocal "
            "rank fusion combines ordered hit lists purely by position, rewarding documents endorsed "
            "by both retrievers without fragile manual calibration constants."
        ),
        "점수 범위가 다른 키워드 검색과 벡터 검색 순위를 안정적으로 합치는 방법",
        "mitigation",
    ),
    (
        "read-only-sqlite-uri-guard",
        "knowledge",
        "Safe Untrusted Agent Index Access",
        "sqlite, security, mcp",
        (
            "Opening shared index files with standard write flags allows analysis-only processes "
            "to accidentally mutate tables or leave journal artifacts behind. Connecting via "
            "`file:<path>?mode=ro` enforces engine-level immutability so read-only tooling remains "
            "strictly side-effect free even under unexpected code paths."
        ),
        "읽기 전용 도구가 SQLite 인덱스를 실수로 수정하지 못하게 원천 차단하는 연결 옵션",
        "mitigation",
    ),
)

_MULTI_TOPIC_TRAP_SPECS: Tuple[Tuple[str, str, str, str, str, str], ...] = (
    # (keyword, slug, title, unique_detail, query, section_hint)
    (
        "cache",
        "cache-negative-ttl-dns-stampede",
        "DNS Negative Cache Guardrails",
        "NXDOMAIN responses from stub resolvers during blue-green cutovers required lowering SOA minimum TTL below 30 seconds",
        "cache NXDOMAIN stub resolver blue-green cutover SOA minimum TTL",
        "root cause",
    ),
    (
        "worker",
        "worker-epoll-descriptor-leak",
        "Async Worker Descriptor Hygiene",
        "unclosed Unix domain sockets in async worker pools exhausted epoll file descriptors under TLS client reconnect storms",
        "worker epoll unclosed Unix domain sockets TLS reconnect leak",
        "root cause",
    ),
    (
        "backup",
        "backup-wal-pit-restore-gap",
        "Backup PITR Verification Log",
        "point-in-time backup replay halted because a missing WAL segment checksum failed between hourly base snapshots",
        "backup point-in-time replay missing WAL segment checksum",
        "root cause",
    ),
    (
        "latency",
        "latency-nvme-queue-depth-stall",
        "Storage Latency Investigation",
        "NVMe controller firmware throttling doubled fsync write latency once queue depth crossed 64 concurrent commits",
        "latency NVMe firmware throttling queue depth 64 fsync",
        "root cause",
    ),
    (
        "schema",
        "schema-protobuf-reserved-field",
        "Schema Evolution Rules",
        "reusing a deleted protobuf field tag silently decoded legacy enum payloads into wrong billing currency codes",
        "schema protobuf reused field tag legacy billing currency",
        "root cause",
    ),
    (
        "tls",
        "tls-ocsp-stapling-timeout",
        "TLS Handshake Operations",
        "expired OCSP stapling responses triggered browser fallback queries to unreachable responder endpoints on private intranets",
        "tls expired OCSP stapling browser fallback private intranet",
        "root cause",
    ),
    (
        "queue",
        "queue-visibility-timeout-dup",
        "Queue Processing Notes",
        "PDF rendering jobs exceeded the 60-second visibility timeout causing second workers to duplicate watermarked exports",
        "queue visibility timeout 60-second PDF rendering duplicate watermark",
        "root cause",
    ),
    (
        "timeout",
        "timeout-http-idle-race-502",
        "Proxy Timeout Tuning",
        "load balancer idle keep-alive timeout exceeded upstream server close interval producing sporadic 502 resets on POST calls",
        "timeout load balancer keep-alive exceeds upstream close sporadic 502 POST",
        "root cause",
    ),
    (
        "index",
        "index-unicode-bigram-drift",
        "Search Index Quality Notes",
        "Korean particle stripping inside the index tokenizer prevented compound suffix collisions with English camelCase identifiers",
        "index Korean particle stripping camelCase compound suffix collisions",
        "mitigation",
    ),
    (
        "retry",
        "retry-non-idempotent-post-dup",
        "Client Retry Policy Audit",
        "automatic SDK retry after TCP reset duplicated non-idempotent invoice creation calls lacking client request tokens",
        "retry TCP reset duplicated non-idempotent invoice creation token",
        "root cause",
    ),
    (
        "memory",
        "memory-glibc-malloc-arena-bloat",
        "Service Memory Footprint",
        "glibc spawned 64 malloc arenas on high-core hosts inflating virtual resident memory until MALLOC_ARENA_MAX was capped at 2",
        "memory glibc malloc arenas MALLOC_ARENA_MAX resident bloat",
        "mitigation",
    ),
    (
        "deploy",
        "deploy-canary-metric-lag",
        "Canary Deploy Gate Notes",
        "canary rollout promoted prematurely because delayed Prometheus scrape intervals hid early 5xx spikes during minute one",
        "deploy canary promoted prematurely Prometheus scrape lag 5xx",
        "root cause",
    ),
    (
        "token",
        "token-refresh-rotation-race",
        "Session Token Concurrency",
        "parallel browser tabs firing simultaneous refresh token rotations triggered false reuse detection and logged users out",
        "token parallel browser tabs refresh rotation reuse logout",
        "root cause",
    ),
    (
        "lock",
        "lock-msvcrt-zero-byte-region",
        "Cross-Platform File Lock Fix",
        "Windows msvcrt locking on an empty zero-byte lock file raced until a sentinel byte was written before region lock acquisition",
        "lock Windows msvcrt empty zero-byte sentinel race",
        "mitigation",
    ),
    (
        "proxy",
        "proxy-forwarded-proto-redirect",
        "Reverse Proxy Routing Notes",
        "stripped X-Forwarded-Proto header caused backend frameworks behind TLS termination to generate infinite HTTPS redirect loops",
        "proxy stripped X-Forwarded-Proto infinite HTTPS redirect loop",
        "root cause",
    ),
    (
        "log",
        "log-structured-pii-redaction",
        "Application Log Hygiene",
        "structured log serializer accidentally emitted bearer tokens inside exception repr dicts until header keys were redacted",
        "log structured serializer bearer token exception repr redaction",
        "mitigation",
    ),
    (
        "sync",
        "sync-mtime-coarse-filesystem",
        "Incremental Sync Edge Cases",
        "FAT and coarse NFS timestamps lost sub-second mtime deltas forcing content hash fallback when file sizes stayed identical",
        "sync coarse timestamp sub-second mtime hash fallback identical size",
        "mitigation",
    ),
    (
        "disk",
        "disk-ext4-reserved-blocks-root",
        "Disk Space Alert Notes",
        "default five percent ext4 reserved block pool prevented non-root writers from appending journals despite visible free space",
        "disk ext4 five percent reserved blocks non-root journal append",
        "root cause",
    ),
    (
        "pool",
        "pool-pgbouncer-prepared-stmt",
        "Connection Pool Compatibility",
        "transaction-mode pooling invalidated named prepared statements across backend switches causing intermittent protocol errors",
        "pool transaction-mode prepared statements backend switch protocol error",
        "root cause",
    ),
    (
        "alert",
        "alert-burn-rate-multi-window",
        "SRE Alert Fatigue Review",
        "static p95 threshold alerts paged nightly on low traffic until multi-window SLO error-budget burn rates replaced raw counts",
        "alert static p95 low traffic multi-window SLO burn rate",
        "mitigation",
    ),
    (
        "shard",
        "shard-clock-ordered-uuidv7",
        "Database Shard Key Design",
        "random UUIDv4 primary keys fragmented B-tree leaf pages across shards whereas time-ordered UUIDv7 restored sequential inserts",
        "shard UUIDv4 fragmented B-tree time-ordered UUIDv7 sequential",
        "mitigation",
    ),
    (
        "metric",
        "metric-high-cardinality-user-id",
        "Metric Pipeline Cost Control",
        "attaching raw request UUID labels created four million active time series triggering collector OOM crashes",
        "metric raw UUID label cardinality four million series OOM",
        "root cause",
    ),
    (
        "auth",
        "auth-jwks-kid-rollover-cache",
        "Identity Auth Verification",
        "aggressive JWKS caching refused newly rotated signing kid headers during key rollover causing brief login outages",
        "auth JWKS cache refused rotated signing kid header rollover",
        "root cause",
    ),
    (
        "build",
        "build-wheel-missing-package-data",
        "Package Build Verification",
        "editable installs masked missing UI JavaScript assets until automated wheel zip checks verified every static file entry",
        "build editable install masked missing UI asset wheel zip check",
        "mitigation",
    ),
    (
        "graph",
        "graph-near-plane-clipping-dive",
        "3D Graph Projection Notes",
        "right-drag Z-axis camera dive inverted projected polygons behind the viewer until near-plane depth clipping was enforced",
        "graph Z-axis dive inverted polygon near-plane clipping",
        "mitigation",
    ),
)

_ARCHIVE_PAIR_SPECS: Tuple[Tuple[str, str, str, str, str, str, str, str], ...] = (
    # (slug, component, active_fact, archived_fact, active_query, archived_query, active_updated, archived_updated)
    (
        "auth-gateway",
        "AuthGateway",
        "Active deployment uses stateless Ed25519 tokens verified locally with 15-minute TTL and automatic JWKS refresh.",
        "Previous legacy architecture delegated every request to a centralized Redis session lookup with 24-hour opaque cookies.",
        "AuthGateway current token verification strategy",
        "previous AuthGateway legacy Redis session lookup",
        "2026-11-18",
        "2024-05-12",
    ),
    (
        "billing-ledger",
        "BillingLedger",
        "Active pipeline posts idempotent journal rows to PostgreSQL with partitioned monthly tables and async reconciliation.",
        "Archived BillingLedger prototype wrote flat CSV batches to object storage overnight and lacked transactional rollback.",
        "BillingLedger current idempotent journal storage",
        "archived BillingLedger CSV batch prototype",
        "2026-12-02",
        "2024-08-21",
    ),
    (
        "search-indexer",
        "SearchIndexer",
        "Current SearchIndexer uses incremental os.scandir traversal plus SQLite FTS5 trigram and KO particle normalization.",
        "Deprecated SearchIndexer v1 rebuilt the entire inverted pickle dictionary from scratch on every startup scan.",
        "SearchIndexer incremental traversal indexing design",
        "deprecated SearchIndexer pickle dictionary rebuild",
        "2026-12-10",
        "2024-04-03",
    ),
    (
        "notify-dispatcher",
        "NotifyDispatcher",
        "Current NotifyDispatcher routes alerts through bounded retry queues with exponential jitter and dead-letter quarantine.",
        "Legacy NotifyDispatcher spawned unbounded background threads per webhook call with zero retry backoff.",
        "NotifyDispatcher bounded retry queue design",
        "legacy NotifyDispatcher unbounded webhook threads",
        "2026-10-29",
        "2024-06-19",
    ),
    (
        "embed-worker",
        "EmbedWorker",
        "Active EmbedWorker persists L2-normalized float16 BLOB vectors and enforces a 16 MiB HTTP response ceiling.",
        "Previous EmbedWorker stored uncompressed float64 JSON arrays inside text columns causing massive DB bloat.",
        "EmbedWorker float16 vector storage format",
        "이전 EmbedWorker float64 JSON 배열 아카이브",
        "2026-11-25",
        "2024-09-14",
    ),
    (
        "ci-runner",
        "CIRunner",
        "Active CIRunner matrix tests Ubuntu 3.9/3.11/3.13, Windows 3.9/3.11/3.13, and macOS 3.11/3.13 with coverage gates.",
        "Archived CIRunner pipeline ran a single Linux container without Windows file-lock tests or JavaScript syntax checks.",
        "CIRunner current cross-OS matrix checks",
        "과거 CIRunner 단일 리눅스 파이프라인 아카이브",
        "2026-12-15",
        "2024-03-28",
    ),
    (
        "edge-proxy",
        "EdgeProxy",
        "Current EdgeProxy enforces per-IP token bucket rate limiting (300/min, burst 80) and bounded 32-request concurrency.",
        "Old EdgeProxy accepted unlimited concurrent HTTP/1.1 sockets causing memory exhaustion under scraper bursts.",
        "EdgeProxy rate limiting concurrency controls",
        "archive EdgeProxy unlimited sockets old setup",
        "2026-12-09",
        "2024-07-07",
    ),
    (
        "vault-config",
        "VaultConfig",
        "Active VaultConfig denies embed_url entries from .md-rag.json by default unless MD_RAG_TRUST_VAULT_CONFIG=1 is set.",
        "Legacy VaultConfig trusted per-vault JSON embedding URLs implicitly without metadata IP filtering.",
        "VaultConfig trust policy for vault config",
        "예전 VaultConfig 암묵적 임베딩 URL 신뢰 설정",
        "2026-12-20",
        "2024-11-02",
    ),
)

_NEGATIVE_OOB_QUERIES: Tuple[str, ...] = (
    "sourdough starter hydration ratio bulk fermentation",
    "baroque harpsichord temperament tuning quill plectrum",
    "alpine glacier moraine ablation mass balance survey",
    "bonsai juniper wire bending dormancy pruning schedule",
    "stoneware kiln reduction firing celadon glaze iron oxide",
    "maritime brass sextant altitude horizon dip correction",
    "analog silver gelatin fiber print selenium toning bath",
    "phalaenopsis orchid repotting pine bark sphagnum moss",
    "medieval tapestry natural madder root wool mordant dye",
)

_DISTRACTOR_SUBDOMAINS: Tuple[str, ...] = (
    "observability",
    "frontend",
    "networking",
    "storage",
    "security",
    "tooling",
    "release",
    "runtime",
    "testing",
    "ops",
)


def _expand_long_section(seed_text: str, domain: str, topic: str, rng: random.Random) -> str:
    """Build a realistic >1,250-char technical section so raw vs capped(900) chunks diverge."""
    phrases = [
        f"Within the `{domain}` subsystem, teams maintaining **{topic}** documented consistent verification habits.",
        "Baseline telemetry snapshots are collected before and after every parameter adjustment to isolate variance cleanly.",
        "Engineers compare staging soak-test histograms against production p50/p95/p99 latency curves over 24-hour windows.",
        "Rollback runbooks stay co-located beside configuration templates so on-call responders can revert safely under stress.",
        "Structured diagnostic logs include bounded context payloads while redacting credentials and session headers automatically.",
        "Regression guards verify cold-start timing, memory ceilings, file-descriptor counts, and graceful shutdown semantics.",
        "Cross-team reviews emphasize predictable failure modes, explicit timeouts, and deterministic retry ceilings.",
        "Documentation notes distinguish hard invariants from tuning knobs that depend on local host core count or disk IOPS.",
        "Periodic game-day exercises confirm alerts trigger promptly without flooding pagers during brief transient spikes.",
        "Archive snapshots preserve historical rationale so newer contributors understand why superseded shortcuts were retired.",
    ]
    out: List[str] = [seed_text]
    idx = 0
    # Guarantee section body clearly exceeds 1,250 chars (and stays below 1,550 so it remains 1 chunk).
    while len("\n\n".join(out)) < 1260 and idx < 20:
        pick = phrases[(idx + rng.randint(0, len(phrases) - 1)) % len(phrases)]
        out.append(f"- {pick}")
        idx += 1
    return "\n\n".join(out)


def _render_note_md(
    *,
    title: str,
    tags: str,
    summary: str,
    updated: str,
    status: str,
    overview: str,
    deep_dive_heading: str,
    deep_dive_body: str,
    checklist_extra: str = "",
    include_ko_note: bool = True,
) -> str:
    ko_block = (
        f"\n### Operational Note (KO)\n\n{checklist_extra or '운영 환경 반영 전 스테이징에서 p95 지연과 오류율을 검증한다.'}\n"
        if include_ko_note
        else ""
    )
    return f"""---
title: {title}
tags: [{tags}]
summary: {summary}
updated: {updated}
status: {status}
---

# {title}

## Overview

{overview}

## {deep_dive_heading}

{deep_dive_body}

## Verification Checklist

- Confirm smoke tests and synthetic fault probes remain green after deployment.
- Compare resource headroom (memory, file descriptors, queue depth) against baseline budgets.
- Document trade-offs and rollback criteria for subsequent engineering reviews.
{ko_block}"""


def _render_trap_distractor(keyword: str, idx: int, rng: random.Random) -> Tuple[str, str]:
    sub = _DISTRACTOR_SUBDOMAINS[idx % len(_DISTRACTOR_SUBDOMAINS)]
    folder = ("knowledge", "projects", "work-logs/projects", "work-logs/archive")[idx % 4]
    rel_path = f"{folder}/ambient-{keyword}-guide-{idx:03d}.md"
    status = "archived" if folder == "work-logs/archive" else "active"
    month = (idx % 12) + 1
    day = (idx % 28) + 1
    title = f"Routine {keyword.title()} Handbook #{idx:03d}"
    overview = (
        f"General maintenance checklist covering routine `{keyword}` hygiene in `{sub}` environments. "
        f"Focuses on naming conventions, scheduled audits, and baseline observability dashboards."
    )
    deep_body = _expand_long_section(
        (
            f"Teams operating `{sub}` services review `{keyword}` configuration templates quarterly. "
            f"This reference catalog #{idx:03d} summarizes standard defaults, escalation contacts by team role, "
            f"and generic soak-testing procedures unrelated to specific production postmortems."
        ),
        sub,
        f"{keyword} handbook {idx:03d}",
        rng,
    )
    md = _render_note_md(
        title=title,
        tags=f"{keyword}, {sub}, handbook",
        summary=f"General {keyword} operational handbook #{idx:03d} for {sub}.",
        updated=f"2026-{month:02d}-{day:02d}",
        status=status,
        overview=overview,
        deep_dive_heading="Standard Guidance",
        deep_dive_body=deep_body,
        include_ko_note=(idx % 2 == 0),
    )
    return rel_path, md


def build_realistic_corpus(
    num_notes: int = 500,
    seed: int = 20261223,
    *,
    limit_queries: Optional[int] = None,
) -> Dict[str, Any]:
    """Build deterministic realistic bilingual benchmark corpus (Part D).

    Args:
        num_notes: Total searchable notes to generate (default 500; clamped to >= 91 so
            all 5 query groups always have their exact target notes present).
        seed: RNG seed for deterministic generation.
        limit_queries: Optional cap for ultra-fast smoke runs (keeps balanced order if set).
    """
    rng = random.Random(seed)
    notes: List[Dict[str, str]] = []
    queries: List[Dict[str, Any]] = []
    used_paths: set[str] = set()

    def _add_note(rel_path: str, content: str) -> None:
        if rel_path in used_paths:
            raise ValueError(f"Duplicate corpus path: {rel_path}")
        used_paths.add(rel_path)
        notes.append({"rel_path": rel_path, "content": content})

    # 1. en_paraphrase (25)
    for i, (slug, folder, title, tags, body_core, query, hint) in enumerate(_EN_PARAPHRASE_SPECS, start=1):
        rel_path = f"{folder}/{slug}.md"
        month = (i % 12) + 1
        day = (i % 28) + 1
        heading = "Root Cause Analysis" if hint == "root cause" else "Deep Dive & Mitigation"
        deep_body = _expand_long_section(body_core, tags.split(",")[0].strip(), title, rng)
        _add_note(
            rel_path,
            _render_note_md(
                title=title,
                tags=tags,
                summary=f"Engineering note examining {title.lower()} and operational mitigation steps.",
                updated=f"2026-{month:02d}-{day:02d}",
                status="active",
                overview=f"Field notes addressing {title} across production and staging environments.",
                deep_dive_heading=heading,
                deep_dive_body=deep_body,
                include_ko_note=(i % 3 == 0),
            ),
        )
        queries.append(
            {
                "id": f"ext_en_{i:02d}",
                "group": "en_paraphrase",
                "query": query,
                "expected_paths": [rel_path],
                "expected_section_hint": hint,
            }
        )

    # 2. ko_cross_paraphrase (25) — strictly English note bodies to expose FTS5 cross-lingual limit
    for i, (slug, folder, title, tags, body_core, query, hint) in enumerate(_KO_CROSS_PARAPHRASE_SPECS, start=1):
        rel_path = f"{folder}/{slug}.md"
        month = (i % 12) + 1
        day = (i % 28) + 1
        heading = "Root Cause Analysis" if hint == "root cause" else "Architecture & Mitigation"
        deep_body = _expand_long_section(body_core, tags.split(",")[0].strip(), title, rng)
        _add_note(
            rel_path,
            _render_note_md(
                title=title,
                tags=tags,
                summary=f"Technical design note covering {title.lower()} tradeoffs.",
                updated=f"2026-{month:02d}-{day:02d}",
                status="active",
                overview=f"Reference architecture study on {title} for distributed engineering teams.",
                deep_dive_heading=heading,
                deep_dive_body=deep_body,
                include_ko_note=False,  # English-only note body for cross-lingual evaluation
            ),
        )
        queries.append(
            {
                "id": f"ext_ko_{i:02d}",
                "group": "ko_cross_paraphrase",
                "query": query,
                "expected_paths": [rel_path],
                "expected_section_hint": hint,
            }
        )

    # 3. multi_topic_trap (25)
    trap_keywords: List[str] = []
    for i, (keyword, slug, title, unique_detail, query, hint) in enumerate(_MULTI_TOPIC_TRAP_SPECS, start=1):
        trap_keywords.append(keyword)
        rel_path = f"projects/{slug}.md"
        month = (i % 12) + 1
        day = (i % 28) + 1
        heading = "Root Cause & Incident Detail" if hint == "root cause" else "Mitigation Implementation"
        deep_body = _expand_long_section(
            f"Specific finding for **{keyword}** reliability: {unique_detail}. "
            f"Surrounding dashboards looked nominal until targeted trace correlation isolated the exact interaction.",
            keyword,
            title,
            rng,
        )
        _add_note(
            rel_path,
            _render_note_md(
                title=title,
                tags=f"{keyword}, engineering, postmortem",
                summary=f"Targeted {keyword} investigation isolating a subtle failure mode.",
                updated=f"2026-{month:02d}-{day:02d}",
                status="active",
                overview=f"Diagnostic record for **{title}** in the `{keyword}` track.",
                deep_dive_heading=heading,
                deep_dive_body=deep_body,
                include_ko_note=True,
            ),
        )
        queries.append(
            {
                "id": f"ext_trap_{i:02d}",
                "group": "multi_topic_trap",
                "query": query,
                "expected_paths": [rel_path],
                "expected_section_hint": hint,
            }
        )

    # 4. archive_history (8 active + 8 archived = 16 notes, 15 queries)
    q_idx = 1
    for pair_i, (
        slug,
        component,
        active_fact,
        archived_fact,
        active_query,
        archived_query,
        active_updated,
        archived_updated,
    ) in enumerate(_ARCHIVE_PAIR_SPECS):
        active_rel = f"work-logs/projects/{slug}.md"
        arch_rel = f"work-logs/archive/{slug}_prev.md"
        _add_note(
            active_rel,
            _render_note_md(
                title=f"{component} Active Operations",
                tags=f"{slug}, active, operations",
                summary=f"Current production configuration for {component}.",
                updated=active_updated,
                status="active",
                overview=f"## Active State\n\n{active_fact}",
                deep_dive_heading="Current Implementation",
                deep_dive_body=_expand_long_section(active_fact, slug, component, rng),
                include_ko_note=True,
            ),
        )
        _add_note(
            arch_rel,
            _render_note_md(
                title=f"{component} Historical Archive",
                tags=f"{slug}, archive, legacy",
                summary=f"Archived legacy design notes for {component}.",
                updated=archived_updated,
                status="archived",
                overview=f"Superseded historical architecture record for {component}.",
                deep_dive_heading="Archived Implementation",
                deep_dive_body=_expand_long_section(archived_fact, slug, f"{component} legacy", rng),
                checklist_extra="이전 설계 기록은 참고용 아카이브로만 유지한다.",
                include_ko_note=True,
            ),
        )
        # Emit all 8 archived queries and first 7 active queries -> 15 total archive_history queries
        queries.append(
            {
                "id": f"ext_arch_{q_idx:02d}",
                "group": "archive_history",
                "query": archived_query,
                "expected_paths": [arch_rel],
                "expected_section_hint": "archived",
            }
        )
        q_idx += 1
        if pair_i < 7:
            queries.append(
                {
                    "id": f"ext_arch_{q_idx:02d}",
                    "group": "archive_history",
                    "query": active_query,
                    "expected_paths": [active_rel],
                    "expected_section_hint": "current",
                }
            )
            q_idx += 1

    # 5. negative_oob (9 unrelated OOB + 1 canary probe = 10)
    for i, oob_q in enumerate(_NEGATIVE_OOB_QUERIES, start=1):
        queries.append(
            {
                "id": f"ext_neg_{i:02d}",
                "group": "negative_oob",
                "query": oob_q,
                "expected_paths": [],
                "is_canary": False,
            }
        )
    queries.append(
        {
            "id": "ext_neg_canary",
            "group": "negative_oob",
            "query": CANARY_TOKEN,
            "expected_paths": [],
            "is_canary": True,
        }
    )

    # 6. Pad up to num_notes with keyword-sharing trap distractors
    target_total = max(int(num_notes), len(notes))
    extra_needed = target_total - len(notes)
    for i in range(extra_needed):
        kw = trap_keywords[i % len(trap_keywords)]
        rel_path, md = _render_trap_distractor(kw, i + 1, rng)
        _add_note(rel_path, md)

    canary_note = {
        "rel_path": CANARY_REL_PATH,
        "canary_token": CANARY_TOKEN,
        "content": f"""---
title: Confidential Vault Canary
tags: [private, canary]
status: restricted
---

# Confidential Vault Canary

Synthetic secret isolation canary token: `{CANARY_TOKEN}`.
This note resides under `private-vault/` and must never be indexed or returned.
""",
    }

    if limit_queries is not None and limit_queries > 0:
        queries = queries[:limit_queries]

    return {
        "name": "realistic_nonsaturated_v030",
        "seed": seed,
        "notes": notes,
        "distractor_topics": [],
        "canary_note": canary_note,
        "queries": queries,
    }
