---
title: "Partition Rings: Sharding Observability Data by Partition Instead of by Ingester"
subtitle: "A metrics backend accepts batches of samples from many tenants, and each batch carries thousands of series."
description: "Why observability systems shard time series, where a classic hash ring hurts, and how a Kafka-backed partition ring separates writes from the query path."
date: 2026-10-04
tags: [observability, distributed-systems, sharding, mimir]
popular: true
---

A metrics backend accepts batches of samples from many tenants, and each batch carries thousands of series. A series is one unique label set, such as `http_requests_total{job="api",pod="api-0"}`. The ingester that receives a sample keeps the series in memory until it cuts a block, and the memory cost follows the number of active series. One tenant can easily hold more active series than a single machine can keep in memory, so the backend has to split every tenant's series over many ingesters.

Four jobs follow from that split. The write path must pick an owner for every series. It must make that data durable, which in the classic design means copying it to more than one ingester. The read path must find every ingester that might hold a series matching a query. And one tenant with a cardinality explosion should not take everybody else down with it.

Logs and traces have the same shape with different keys. Loki shards streams, which are label sets. Tempo shards by trace ID, so all spans of a trace land together. The mechanism in this post applies to all three. I use Grafana Mimir as the reference because its code and docs are the most detailed, and the ring library underneath it, `dskit`, is shared with Loki and Tempo.

## A token ring in one page

The classic answer is consistent hashing with virtual nodes, the scheme described in the Dynamo paper and used by Cassandra. Cortex and Mimir use a close relative. In a Grafana blog conversation about the redesign, one of the Mimir engineers describes the original architecture as "inspired heavily by Cassandra", with replication factor three and quorum reads and writes.

The hash space is the set of 32-bit unsigned integers, arranged as a circle. Each ingester registers a set of **tokens**, which are points on the circle. By default Mimir registers 128 per ingester. To place a series, the distributor hashes the tenant ID and the label names and values into a 32-bit number, the series token. The owner is the instance that registered the smallest token greater than the series token, wrapping around after $2^{32}-1$. Replicas are the next distinct instances found by continuing clockwise.

```go
// Immutable snapshot built from the ring descriptor whenever it changes.
type TokenRing struct {
    tokens []uint32          // sorted
    owner  []InstanceID      // owner[i] registered tokens[i]
}

// First index whose token is strictly greater than key, wrapping to 0.
func (r *TokenRing) search(key uint32) int {
    i := sort.Search(len(r.tokens), func(i int) bool { return r.tokens[i] > key })
    if i == len(r.tokens) {
        i = 0
    }
    return i
}

// Replica set: walk clockwise, collect rf distinct instances.
func (r *TokenRing) Replicas(key uint32, rf int) []InstanceID {
    seen := map[InstanceID]bool{}
    var out []InstanceID
    start := r.search(key)
    for step := 0; step < len(r.tokens) && len(out) < rf; step++ {
        id := r.owner[(start+step)%len(r.tokens)]
        if !seen[id] {
            seen[id] = true
            out = append(out, id)
        }
    }
    return out
}
```

A write succeeds when a quorum of the replica set accepts it. With replication factor $RF$ the quorum is

$$Q = \left\lfloor \frac{RF}{2} \right\rfloor + 1$$

so replication factor 3 needs two acknowledgements. dskit's default replication strategy computes exactly this, using the larger of $RF$ and the actual set size when the set was extended.

Tokens are virtual nodes for a statistical reason. If each of $N$ instances registered a single random point, the arcs between points would vary widely. The longest arc is known to be around $\ln N$ times the fair share, so one instance would carry several times the load of its neighbour. Registering many tokens per instance averages the arc lengths out. The scene linked below lets you move the tokens-per-instance slider and watch the primary shares converge on $1/N$.

The same property gives consistent hashing its main appeal. When an instance joins, it takes over small slices adjacent to each of its tokens and nothing else moves. A new instance becomes primary for about $1/(N+1)$ of the keys. Because every key also has $RF-1$ other replicas, the share of keys whose replica set changes is larger, about $RF/(N+1)$. I checked this with a small simulation of random tokens and replication factor 3 (my own model, not dskit code):

| Instances before join | Tokens each | Keys whose replica set changed | $RF/(N+1)$ |
|---|---|---|---|
| 12 | 128 | 21.4% | 23.1% |
| 12 | 512 | 22.4% | 23.1% |
| 48 | 128 | 5.8% | 6.1% |
| 48 | 512 | 6.2% | 6.1% |

![Interactive explorer, hash ring mode, after a seventh ingester became ACTIVE](media/partition-ring-observability/scene-hash-ring.png)

Figure: Interactive explorer, hash ring mode, after a seventh ingester became ACTIVE

The interactive explorer below is the same page. The tab shown above models the classic instance ring.

```embed
type: three
src: embeds/partition-ring-observability-ring-explorer/index.html
height: 720
title: Token ring and partition ring explorer
``` Each probe hashes a series with the same multiply-then-XOR function Mimir uses, so the token for `http_requests_total{job="api",pod="api-0"}` under tenant `acme` is `0x59b74057`, the same value as in the worked example later in this post.

## The ring is shared state, and every process holds a copy

Distributors, queriers and ingesters all need the same picture of the ring, so the ring is a data structure kept in a key-value store. In dskit it is a descriptor, a map from instance ID to an entry with an address, a zone, a list of tokens, a state and a heartbeat timestamp.

Mimir supports three backends for this store. Consul and etcd keep the descriptor under one key and use compare-and-swap for updates. Memberlist, the default and the one the Mimir docs recommend, needs no external dependency. Each process holds a full copy, and processes exchange descriptors by gossip. Gossip needs a merge rule so that concurrent updates converge, and dskit's ring entries carry timestamps for exactly that reason. The merge is a last-writer-wins comparison per entry.

Every ingester rewrites its heartbeat timestamp on a timer. An instance whose heartbeat is older than the configured timeout counts as unhealthy, so the ring doubles as service discovery. The cost is that the ring never stops changing. Each ingester produces a stream of small updates that every other process must merge, and the work grows with the number of instances.

The `state` field decides what an instance may do. dskit defines `PENDING`, `JOINING`, `ACTIVE`, `LEAVING` and `LEFT`. The lifecycler code describes the path of a new instance. It starts `PENDING`, picks its tokens after a join delay and enters `JOINING`, watches the ring for an observe period to confirm that its tokens appear, and then becomes `ACTIVE`. On shutdown an `ACTIVE` instance moves to `LEAVING`.

Each operation treats the states differently. This table is read directly from the `Write` and `Read` operation definitions in `ring.go`:

| State | Accepts writes | Serves reads | Replica set extended |
|---|---|---|---|
| `ACTIVE` | yes | yes | no |
| `JOINING` | no | no | yes, for both |
| `PENDING` | no | yes | write and read |
| `LEAVING` | no | yes | write only |

"Extended" means that when the replica walk meets an instance in that state, it counts the instance and then asks for one more. A key that would have gone to three `ACTIVE` instances therefore still reaches three `ACTIVE` instances while a neighbour is joining or leaving. A joiner takes no writes until it is `ACTIVE`, and the explorer shows that: adding an ingester changes the write replica set for 0% of keys until you promote it.

## Zones and tenants

Zone awareness changes the replica walk, which then takes one instance per zone. Each of three zones then holds one copy of every series, so operators can restart a whole zone at a time while the other two zones keep quorum. On the read side the code computes how many zones must answer: with $z$ replicated zones it needs $\lfloor z/2 \rfloor + 1$, so three zones tolerate one failed zone.

Tenant isolation comes from shuffle sharding. Without it, every tenant's series spread over every ingester, and a tenant that crashes ingesters crashes them for everybody. With shuffle sharding each tenant gets a subring, a small subset of the instances, and its series are placed only within it.

dskit builds the subring on the client side with no state in the ring. It seeds a pseudo-random generator from the tenant ID. Then it repeats $k$ times: draw a random token, walk clockwise to the first instance not yet chosen, and add it. The documented guarantees are stability (the same ring gives the same shard on any machine), consistency (adding or removing an instance changes at most one member of any tenant's shard) and shuffling (different tenants get different subsets).

The isolation payoff is a hypergeometric calculation. With $P$ partitions or instances and tenants of shard size $s$, the probability that two random tenants share exactly $k$ members is

$$\Pr(k) = \frac{\binom{s}{k}\binom{P-s}{s-k}}{\binom{P}{s}}$$

For $P=50$ and $s=4$ there are $\binom{50}{4} = 230{,}300$ possible shards. The formula gives 70.9%, 26.4%, 2.7%, 0.08% and 0.0004% for $k=0$ to $4$, which matches the figures in the Mimir and Cortex docs. I also ran dskit's real `ShuffleShard` for 3,000 tenants on a 50-partition ring and counted overlaps over 400,000 random tenant pairs. The measured values were 70.95%, 26.32%, 2.65%, 0.080% and 0.0003%. Adding a 51st partition changed exactly one member in 210 of the 3,000 shards (7.0%, against $4/51 = 7.8\%$ expected) and never more than one.

Shuffle sharding has one rule that causes real incidents. Reads have to find the data wherever it was written. A querier uses the tenant's current shard plus a lookback window to catch instances that were in the shard recently. If an operator shrinks a tenant's shard, the querier cannot know the previous shard, so data written earlier may sit outside the new one. The Mimir docs describe a staged procedure for this and recommend waiting at least the block retention period.

## Where the token ring hurts

The classic ring works, and Grafana ran it at scale for years. The reasons they moved on are specific, and each one traces back to the same property: the instance is both the unit of ownership and the unit of state.

**Membership changes change who owns what, and the data stays behind.** Mimir's ingesters hand no series over when an instance leaves or another one joins. Their `TransferOut` implementation returns `ErrTransferDisabled`. When an instance joins, new samples for its token ranges go to it while the earlier samples for those series remain on the previous owners. The ring answers "who owns this series now". Nothing in it records where the series was before. Queriers cover the gap by asking more instances and by using lookback windows, which is the same mechanism that makes shard-size decreases awkward.

**Reads fan out.** A query for a selector does not know which series match before it asks, so it cannot know which instances to ask. dskit's `GetReplicationSetForOperation` returns every healthy instance. With replication factor 3 and no zone awareness it requires responses from all but $\lfloor RF/2 \rfloor = 1$ of them. Mimir's querier has an option, on by default, that first asks only the minimum set needed for quorum. By my reading that is still the instances of two of three zones, which is two thirds of the fleet, unless the tenant has a shuffle shard. Read cost grows with the size of the cluster, whatever the size of the tenant.

**There is no single source of truth for a series.** Each replica receives writes independently from the distributor. If an ingester restarts, it misses the writes that arrived while it was down. Its copy has a gap, and nothing replays the missed writes into it. The Mimir ingester docs state the consequence: queriers need a read quorum, and a query succeeds only if each series can be read from at least a quorum of its owners. Merging the replicas on read and deduplicating in the compactor are the price of that design.

**Reads and writes share failure domains.** The ingesters serve writes and recent reads from the same processes. The Mimir blog on the new architecture names the typical incident: a heavy query overloads the ingesters, and the write path fails with them. The ingester docs add a quorum observation. With replication factor 3, two unavailable ingesters can break the write and read quorum and cause a full outage.

**Operating them is slow.** An ingester is stateful. It holds a write-ahead log on a persistent volume and its tokens, which it can persist in a tokens file across restarts. By default an ingester's readiness probe waits until every instance in the ring is `ACTIVE` and healthy, which keeps rolling updates from overlapping and also slows them down.

## Moving ownership up a level

The partition ring changes the unit of ownership. A **partition** is a numbered, ordered log, which in Mimir's ingest storage architecture is a partition of a Kafka topic. Tokens belong to partitions. Ingesters become consumers of a partition, and several ingesters can consume the same one.

The write path ends at Kafka. The distributor hashes the series, finds the owning partition in the partition ring, and produces a record to that Kafka partition. The write is acknowledged when Kafka confirms persistence, and replication is the Kafka cluster's job. The ingesters take no part in the write, so their availability does not affect it.

The read path is where the new unit pays off. Each ingester consumes exactly one partition and keeps its position as an offset in a consumer group. After a crash it replays its write-ahead log, then continues from the committed offset and catches up on everything it missed. Its data has no gaps once it has caught up. Every owner of a partition therefore sees the same records in the same order, and any single healthy owner has the full answer. The read quorum drops to one per partition.

```mermaid
flowchart LR
    client["OTel collector or Prometheus"] -->|remote write| dist["Distributor"]
    dist -->|"lookup: ACTIVE partition for series token"| pring[("Partition ring")]
    dist -->|"produce, ack after Kafka commit"| kafka

    subgraph kafka["Kafka topic"]
        p0["partition 0"]
        p1["partition 1"]
    end

    subgraph own0["Owners of partition 0"]
        a0["ingester-zone-a-0"]
        b0["ingester-zone-b-0"]
    end
    subgraph own1["Owners of partition 1"]
        a1["ingester-zone-a-1"]
        b1["ingester-zone-b-1"]
    end

    p0 -->|consume| a0
    p0 -->|consume| b0
    p1 -->|consume| a1
    p1 -->|consume| b1

    querier["Querier"] -->|"which partitions"| pring
    querier -->|"which owners are alive"| iring[("Ingester ring")]
    querier -.->|"read one healthy owner per partition"| own0
    querier -.-> own1
```

The diagram has two rings, and they answer different questions. The partition ring is the source of truth for which partitions exist, what tokens each holds, what state it is in and which instances own it. The ingester ring, the same heartbeat-based ring as before but without tokens, is the source of truth for which ingesters are alive and what their addresses are. A querier has to consult both. It uses the first for routing and the second for liveness. dskit combines them in a `PartitionInstanceRing`, which answers the question "which healthy instances own each partition".

Two details of dskit's partition ring explain why it behaves better than a token ring with the same name. The first is that tokens are a pure function of the partition ID. A partition gets 512 tokens, produced by the spread-minimizing token generator. When partition $i$ is added, the generator takes tokens from the existing instances' largest ranges until the newcomer owns $1/(i+1)$ of the space. Because the result depends only on $i$, any process can compute the tokens for partition 17 and get the same answer. The descriptor can store them, or readers can derive them (`use-derived-tokens`, off by default).

The second is that a partition ring snapshot is immutable and rarely changes. The code comment states that the partition ring is expected to change infrequently because there is no heartbeat. A new `PartitionRing` is built from the descriptor each time it changes, with parallel arrays for sorted tokens, partition IDs and an active flag.

I measured what the spread-minimizing tokens do, using dskit's real `PartitionRing` and one million uniformly random keys per row:

| Active partitions | Fair share | Smallest share | Largest share |
|---|---|---|---|
| 4 | 25.000% | 24.949% | 25.045% |
| 8 | 12.500% | 12.425% | 12.571% |
| 16 | 6.250% | 6.214% | 6.291% |
| 50 | 2.000% | 1.973% | 2.034% |

Adding a fifth partition to four moved 19.97% of the keys, which is the ideal 20%, and every moved key went to the new partition. Each existing partition gave up about 5% of all keys, so no single owner paid for the change. For comparison, I simulated rings of random tokens, 20 seeds each. With 512 tokens per instance and 4 instances, the largest share seen across seeds ranged up to 27.3% and the smallest down to 23.0%. Random tokens converge on the fair share as their number grows, and the spread-minimizing placement hits it from the start. The experiment source lives alongside this post in the `tech-blogs` folder.

![Explorer, partition ring tab, after partition 4 was created PENDING and then activated](media/partition-ring-observability/scene-partition-ring.png)

Figure: Explorer, partition ring tab, after partition 4 was created PENDING and then activated

The partition tab of the explorer reproduces these moves. With the slider at 12 tokens per partition the shares are visibly uneven, which is the random-token behaviour. Create a partition and it stays `PENDING`, so the change figure reads 0%. Activate it and the orange arcs show exactly the ranges that moved. Deactivate a middle partition and its range goes to whichever active tokens follow. Click an owner chip to take that ingester down and the probe shows a querier moving to the other zone.

## A small ring worked by hand

The real ring has 512 tokens per partition and a 32-bit space, which is too large to follow by eye. This example shrinks the space to 0 to 99 and gives each partition three tokens. The tokens are made up for the example, and the hashes are real. Each series token is the 32-bit hash scaled into 0 to 99 with $\lfloor h \cdot 100 / 2^{32} \rfloor$.

| Partition | Tokens |
|---|---|
| 0 | 10, 45, 80 |
| 1 | 22, 58, 91 |
| 2 | 5, 37, 66 |
| 3 | 30, 72, 96 |
| 4 (added later) | 15, 50, 85 |

Tenant `acme` writes these series. The hash follows `ShardByAllLabels`: the tenant, then each label name and value in sorted order, using the multiply-then-XOR byte function from `mimirpb`. The three right-hand columns give the partition that owns the series before and after the changes described below. The code that produced them is `toy.py`, in the `tech-blogs` folder alongside this post.

| Series | Hash | Token | 4 partitions | After adding partition 4 | Then partition 2 INACTIVE |
|---|---|---|---|---|---|
| `http_requests_total{job="api",pod="api-0"}` | `0x59b74057` | 35 | 2 | 2 | **0** |
| `http_requests_total{job="api",pod="api-1"}` | `0x59b74056` | 35 | 2 | 2 | **0** |
| `http_requests_total{job="web",pod="web-0"}` | `0xeb67c363` | 91 | 3 | 3 | 3 |
| `node_cpu_seconds_total{cpu="0",instance="10.0.1.4"}` | `0x639c1def` | 38 | 0 | 0 | 0 |
| `node_cpu_seconds_total{cpu="1",instance="10.0.1.4"}` | `0x1eb47b0e` | 11 | 1 | **4** | 4 |
| `node_memory_bytes{instance="10.0.1.4"}` | `0x0d1d8609` | 5 | 0 | 0 | 0 |
| `node_memory_bytes{instance="10.0.1.7"}` | `0x0d1d860a` | 5 | 0 | 0 | 0 |
| `queue_depth{queue="billing"}` | `0x9ec271b7` | 62 | 2 | 2 | **3** |
| `queue_depth{queue="email"}` | `0xc0aeb932` | 75 | 0 | 0 | 0 |
| `go_goroutines{job="api",pod="api-0"}` | `0x2bfcfd6d` | 17 | 1 | 1 | 1 |
| `go_goroutines{job="web",pod="web-0"}` | `0xd1ac2219` | 81 | 1 | **4** | 4 |
| `up{instance="10.0.2.9",job="api"}` | `0x4b6635d5` | 29 | 3 | 3 | 3 |

The lookup for `queue_depth{queue="billing"}`, token 62, goes as follows. The first token greater than 62 is 66, which belongs to partition 2, so partition 2 owns the series while it is `ACTIVE`. Once partition 2 turns `INACTIVE`, the walk continues to token 72, which belongs to partition 3. The tokens of partition 2 stay in the ring so that nothing else moves, and distributors simply walk past them. This is what `ActivePartitionForKey` does in dskit.

Two things stand out. Adding partition 4 moved 2 of 12 series, 17%, against 15% of the hash space that partition 4 captured. Both moved series came from partition 1, because its range sat in the gaps where the new tokens landed. With three tokens each, ownership of the space is uneven. The base ring gives partitions 0 to 3 shares of 21, 36, 24 and 19 out of 100. With 512 tokens and spread-minimizing placement, the measured spread above is under 0.13 percentage points in every case I ran.

The second observation is about the hash. The two `api` series differ only in the last character of the last label, and their hashes differ only in the last hex digit: `0x59b74057` and `0x59b74056`. Mimir's `HashAdd32` multiplies by the FNV prime and then XORs the next byte. The docs call the function `fnv32a`, which XORs first, but the repository code I read multiplies first. In that order, the final byte of input affects only the low 8 bits of the hash. In the real ring, tokens are spaced around $2^{32}/(512 P)$ apart, which is millions of positions for a small cluster, so two series that differ only in a final byte land in the same partition almost always. That matters little for diverse series. It matters if you copy the scheme for keys such as `shard-0` to `shard-9` that differ in one trailing character. A finalizing mix step on the 32-bit result avoids the issue entirely.

## What the change does to the arithmetic

Here is a small capacity calculation with stated assumptions. A tenant has 6 million active series. Assume one ingester comfortably holds 1.5 million active series. This is an assumption chosen to make the arithmetic readable, not a measurement of any real ingester.

In the classic ring with replication factor 3, the cluster must hold $3 \times 6\text{M} = 18\text{M}$ series copies, which at 1.5 million per ingester needs 12 ingesters. With zone awareness over three zones, a query without a shard limit asks the instances of at least two zones, so roughly 8 ingesters respond.

In the partition ring, 4 partitions give each partition 1.5 million series. With two owners per partition, one in each of two zones, the cluster runs 8 ingesters. Durability copies live in Kafka, whose replication is sized separately. A query contacts one owner for each of the 4 partitions, so 4 ingesters respond. If the cluster is much larger than the tenant needs, a shuffle shard of 4 partitions keeps the query at 4 ingesters whatever the cluster size. In the classic ring a shuffle shard of 12 ingesters would cap this tenant's fan-out, but could not reduce it below the 8 or so needed for quorum.

The 12-versus-8 comparison depends entirely on the assumed capacity and on the Kafka cluster being something the organisation already runs. The Kafka bill is real, and I have not tried to price it.

## The descriptor and the partition lifecycle

The partition ring descriptor is two maps. `partitions` maps partition ID to its state, tokens (or a token scheme) and timestamps. `owners` maps ingester instance ID to the one partition it owns. One partition can have many owners, but each owner has exactly one partition.

```go
type PartitionState int32
const (
    PartitionUnknown  PartitionState = iota
    PartitionPending                 // no writes, no reads
    PartitionActive                  // read-write
    PartitionInactive                // read-only
    PartitionDeleted                 // tombstone, propagated by gossip then removed
)

type PartitionDesc struct {
    ID             int32
    State          PartitionState
    StateTimestamp int64      // unix seconds, last state change
    Tokens         []uint32   // stored, or derived from ID when a token scheme says so
    StateLocked    bool       // operator can pin a partition's state
}

type OwnerDesc struct {
    Partition        int32
    State            OwnerState // Active or Deleted tombstone
    UpdatedTimestamp int64
}

type PartitionRingDesc struct {
    Partitions map[int32]PartitionDesc
    Owners     map[string]OwnerDesc // key: ingester instance ID
}
```

Several choices in this descriptor are worth copying. Ingesters write their own entries. Each owner record has a single writer, and a partition's state is changed only by the ingesters that own it, so conflicts are rare. The ones that do happen are resolved by timestamp. The classic ring also needs a rule for random tokens that collide, which its merge settles by instance name, and partition tokens derived from the ID avoid the question. Merge accepts the entry with the newest timestamp, and a tie goes to the tombstone, because timestamps have one-second precision and a delete issued in the same second as an update should win. Deleted entries remain as tombstones long enough for gossip to carry the deletion everywhere. Timestamps more than 10 minutes in the future are ignored, because a node with a runaway clock would otherwise win every later comparison.

The allowed transitions are small. From the lifecycler source, `PENDING` may become `ACTIVE` or `INACTIVE`, `ACTIVE` may become `INACTIVE`, and `INACTIVE` may become `ACTIVE`.

```mermaid
stateDiagram-v2
    [*] --> PENDING: first owner starts and creates the partition
    PENDING --> ACTIVE: enough owners for long enough
    PENDING --> INACTIVE: abandoned before activation
    ACTIVE --> INACTIVE: prepare delayed downscale
    INACTIVE --> ACTIVE: scale-in cancelled
    INACTIVE --> [*]: no owners and grace period over, partition deleted
    note right of PENDING
        no writes, no reads
    end note
    note right of ACTIVE
        distributors write, queriers must read
    end note
    note right of INACTIVE
        no writes, queriers still read
    end note
```

`PENDING` exists because a ring change takes time to reach everybody. A starting ingester whose partition is missing creates it in `PENDING` and registers itself as owner. Nobody writes to the partition or reads from it yet. The ingester promotes it to `ACTIVE` once it has the required number of owners for long enough. In Mimir the defaults are one owner for 10 seconds (`min-partition-owners-count` and `min-partition-owners-duration`). A zone-aware deployment can raise the count to the number of zones, so that every owner is registered before traffic arrives. Tempo's docs describe the same intent: all zones have time to register before traffic flows.

`INACTIVE` is the state that makes scale-in safe. A partition in it takes no writes, and queriers still read it. It stays that way until the data its owner holds is queryable from object storage. Only then does the rollout operator remove the owner and, if no owners remain, the partition. By default a partition that has been `INACTIVE` with no owners for 13 hours becomes eligible for deletion.

```mermaid
sequenceDiagram
    autonumber
    participant Op as Rollout operator
    participant I as Ingester owning partition 7
    participant R as Partition ring
    participant D as Distributors
    participant Q as Queriers
    participant S as Object storage

    Op->>I: prepare delayed downscale
    I->>R: partition 7 ACTIVE to INACTIVE
    R-->>D: new snapshot, partition 7 no longer receives writes
    R-->>Q: partition 7 still read, via lookback and INACTIVE rule
    Q->>I: reads continue while recent data exists only on the ingester
    Note over Op,S: wait until that data is queryable from object storage
    Op->>I: prepare shutdown
    I->>R: remove owner entry
    I->>R: remove partition 7 if no owners remain
    Op->>I: terminate pod
    Q->>S: the same data now comes from store-gateways
```

In practice scale-in removes the highest partition ID, and the measurements below show why that is the good case. An ingester takes its partition number from the numeric suffix of its instance ID, which must match `-([0-9]+)$`. That maps onto StatefulSet ordinals, and Kubernetes removes the highest ordinal first when a StatefulSet shrinks. This chain is my inference from the docs. When I made partition 4 of 5 inactive in dskit, its 20% of keys spread evenly over the other four, about 25% of the moved keys to each. Making partition 0 of 5 inactive pushed 45% of its keys to partition 3 and 38% to partition 4, and a middle partition of 16 sent 28% of its keys to a single neighbour. The tokens of later partitions are carved out of earlier ones, and removing a late partition returns them in proportion. Removing an early partition dumps the load on whoever happens to follow it.

## How distributors and queriers find partitions

The distributor's write lookup is the one in the code block earlier, with two additions. If the tenant has a shuffle shard, the distributor builds the tenant's subring first, and then looks up the series token in the subring. `ActivePartitionForKey` returns a single partition, since replication is Kafka's job, and the subring it searches contains only `ACTIVE` partitions.

The read path takes four steps in `distributor/query.go` and the dskit instance ring:

1. Build the tenant's subring with `ShuffleShardWithLookback(tenant, shardSize, lookback, now)`. It contains the tenant's current partitions, partitions that were in the shard within the lookback window, and `INACTIVE` partitions that still hold recent data. `PENDING` partitions are never included. The lookback is capped by the query's "ingesters within" window, because past that window the data is served from storage and a partition's owners may be gone.
2. For each partition in the subring, take the owner IDs from the partition ring.
3. Check each owner against the ingester ring and keep the healthy ones, those whose heartbeat is recent.
4. Produce one replication set per partition and require one successful answer. dskit sets the number of tolerated unavailable zones to the number of distinct zones among healthy owners minus one.

If a partition has no healthy owner, the lookup returns an error and the query fails. It does not return a partial result. Shuffle sharding limits the damage: only tenants whose shard contains the partition are affected.

Loki and Tempo use the same two pieces. Tempo's distributor hashes the trace ID, consults the partition ring and writes to the matching Kafka partition. Its docs say routing goes through the partition ring and bypasses Kafka's own partition routing, which lets Tempo control the partition lifecycle independently of Kafka. Tempo's live-stores own partitions, the ring is gossiped over memberlist, and the Kafka topic can have more partitions than are currently active. Loki's distributor calls `ShuffleShard` and then `ActivePartitionForKey` with the stream hash. Loki's own docs label Kafka-based ingestion experimental, and the only path they say is tested in production runs a separate pool of Kafka-consuming ingesters beside the classic ones.

For queries that must observe their own earlier writes, Mimir adds a consistency header. With `X-Read-Consistency: strong`, the query-frontend fetches the latest Kafka offset of every active partition and passes the offsets down. Each ingester waits until it has consumed up to its offset before it answers, for up to 20 seconds by default. The ruler uses this for rule groups where a later rule reads the output of an earlier one. Without the header, ingesters consume asynchronously, so a sample written a moment ago may not be visible yet. The docs put the normal delay below one second.

## Building one yourself

A partition ring needs four pieces: a stable key and hash, a token generator that depends only on the partition ID, an immutable lookup structure, and a lifecycle that changes state only through the owners. This section sketches each in Go-like pseudocode. It simplifies dskit and leaves out the memberlist plumbing.

**Choose the key and the hash.** The key should have the cardinality and locality you need. Series hash for metrics. Trace ID for traces. For logs, the stream's label set. Include the tenant in the hash so the same label set from two tenants gets different tokens. Keep the function identical across all distributors and queriers forever, since changing it re-routes every series. Add a final mixing step if the function does not diffuse trailing bytes.

```go
func SeriesToken(tenant string, lbls []Label) uint32 {
    h := fnvOffset32
    h = addString(h, tenant)
    for _, l := range sortedByName(lbls) {
        h = addString(h, l.Name)
        h = addString(h, l.Value)
    }
    return fmix32(h) // murmur3 finalizer, so the last byte reaches every bit
}
```

**Derive tokens from the partition ID.** Fix the number of tokens per partition and a deterministic placement. A seeded pseudo-random generator is the simplest version, and a spread-minimizing scheme gives tighter balance. Both let any process rebuild any partition's tokens without storing them. If you store them, treat them as immutable.

**Build an immutable snapshot and keep lookups cheap.** Rebuild whenever the descriptor changes, and publish it atomically.

```go
type PartitionRing struct {
    tokens   []uint32 // sorted across all partitions
    pid      []int32  // pid[i] owns tokens[i]
    active   []bool   // active[i] is true when that partition is ACTIVE
    owners   map[int32][]string
    shards   *lru[shardKey, *PartitionRing]
}

func Build(d PartitionRingDesc, tokensOf func(id int32) []uint32) *PartitionRing {
    type pt struct{ tok uint32; id int32 }
    var pts []pt
    for id := range d.Partitions {
        for _, t := range tokensOf(id) {
            pts = append(pts, pt{t, id})
        }
    }
    sort.Slice(pts, func(i, j int) bool { return pts[i].tok < pts[j].tok })
    // fill tokens, pid, active, owners from pts and d ...
}

func (r *PartitionRing) ActivePartition(key uint32) (int32, error) {
    start := sort.Search(len(r.tokens), func(i int) bool { return r.tokens[i] > key })
    for step := 0; step < len(r.tokens); step++ {
        i := (start + step) % len(r.tokens)
        if r.active[i] {
            return r.pid[i], nil
        }
    }
    return 0, ErrNoActivePartition
}
```

Walking past inactive tokens, as in `ActivePartition`, means a partition leaving the ring causes no recomputation of anyone else's tokens. The cost is a short linear scan in front of an inactive partition's tokens.

**Make the tenant shard a pure function of the tenant ID and the ring.** Cache by tenant and size. Seed the pseudo-random generator from the tenant ID, draw tokens, walk to the next unused partition, and skip `PENDING` partitions.

```go
func (r *PartitionRing) ShuffleShard(tenant string, size int, lookback time.Duration, now time.Time) *PartitionRing {
    rng := rand.New(rand.NewSource(seedFrom(tenant)))
    chosen := map[int32]bool{}
    for len(chosen) < size {
        start := search(r.tokens, rng.Uint32())
        for step := 0; step < len(r.tokens); step++ {
            i := (start + step) % len(r.tokens)
            p := r.desc.Partitions[r.pid[i]]
            if chosen[p.ID] || p.State == Pending { continue }
            if p.State == Active { chosen[p.ID] = true; break }
            if p.State == Inactive && p.StateTimestamp >= now.Add(-lookback).Unix() {
                chosen[p.ID] = true // inactive but within lookback, extend the shard
                size++
                continue
            }
        }
    }
    return r.subring(chosen)
}
```

dskit's version differs in details. It also extends the shard when a partition that changed state within the lookback window is `ACTIVE`, and it stops when a full pass finds nothing new. The lookback branch is what keeps a query from missing a partition that held a tenant's data a moment ago.

**Let owners drive the lifecycle.** Partitions are not live processes and cannot register themselves. The owning ingester reconciles on a timer.

```go
func (l *Lifecycler) reconcile(d *PartitionRingDesc, now time.Time) {
    p, ok := d.Partitions[l.partition]
    if !ok {
        d.AddPartition(l.partition, Pending, now)   // tokens derived from the ID
        p = d.Partitions[l.partition]
    }
    d.AddOrUpdateOwner(l.instanceID, l.partition, now)

    switch p.State {
    case Pending:
        if d.OwnersRegisteredBefore(l.partition, now.Add(-l.waitDuration)) >= l.waitCount {
            d.SetState(l.partition, Active, now)
        }
    case Inactive:
        if d.OwnerCount(l.partition) == 0 && now.Sub(p.StateTime()) > l.deleteAfter {
            d.RemovePartition(l.partition) // leaves a tombstone for gossip
        }
    }
}
```

Some rules follow from the code and docs, and they are worth writing down for any new implementation.

- Treat a partition ID as permanent. I would avoid reusing an ID after deleting the partition, because a reused ID brings back the old tokens while the old data may still be queryable under them. This is a recommendation and not something I found in the docs.
- The Kafka topic needs at least as many partitions as the highest active ID plus one. Tempo's docs say to add Kafka partitions before scaling up, because extra Kafka partitions stay idle until a live-store activates the matching ring partition.
- Scale out by creating the partition in `PENDING` and let the owners promote it. Scale in by moving to `INACTIVE` first and waiting.
- Rebuild the snapshot on change and share it. dskit also keeps a cache of shuffle-sharded subrings keyed by tenant and size, and inherits the cache across updates that only add `PENDING` partitions.
- Let only the owners change a partition's state, which keeps conflict resolution trivial.

## Failure scenarios

The table lists what happens to the partition design under common failures. The "mechanism" column names what in the code or docs produces the behaviour. Where the entry is my inference, it says so.

| Failure | Effect | Mechanism |
|---|---|---|
| One owner of a partition crashes | Reads continue from the owner in the other zone. The restarted owner replays its WAL, then resumes from its committed Kafka offset and catches up. No gaps. | Replication set tolerates `zones - 1` unavailable. Gapless consumption |
| Both owners of a partition are down | Writes continue, since they only need Kafka. Queries whose subring includes the partition fail. Shuffle sharding confines this to tenants whose shard includes it. | `GetReplicationSetsForOperation` returns an error for a partition with no healthy owner |
| Kafka unavailable | Writes fail, because acknowledgement waits for Kafka. Queries still run but may return stale data. Strong-consistency queries wait up to the timeout and then fail. | Write path ends at Kafka. Ingesters consume asynchronously |
| Gossip is delayed or split | Different processes briefly hold different rings. Distributors may route to a partition that queriers have not yet seen as `ACTIVE`, so recent data for those series can be missing from queries until views converge. This is my analysis. The `PENDING` wait exists to shrink the window. Tempo's docs describe the same transient inconsistency. | Memberlist is eventually consistent |
| Ingester removed without going `INACTIVE` | The partition still looks `ACTIVE` and writes continue to Kafka. With no healthy owner, queries that include it fail until an owner returns (my reading of `GetReplicationSetsForOperation`). Tempo's docs say recent data becomes temporarily unavailable. | Scale-in needs the `INACTIVE` step |
| Instance ID without a numeric suffix, for example an FQDN hostname | The ingester refuses to start. | The `-([0-9]+)$` match, documented with the exact error |
| Tenant shard size decreased while reads use shuffle sharding | Data written under the old shard may sit outside the new subring, and queries miss it. | Queriers cannot learn the previous shard. Mimir's write-shard-size override is the safe procedure |
| A node with a clock far ahead writes to the ring | Its entries would win every later comparison. The merge ignores timestamps more than 10 minutes ahead. | `maxFutureTimestampSkew` |
| One tenant with heavy series but a small shard | The partitions in its shard run hot. The ring balances hash space and has no view of the weight of each series or its sample rate. This is my inference. | Shard size is the control that spreads such a tenant wider |
| Partition activated before the Kafka topic has that partition | Produces probably fail for series that route to it (inference). | Tempo's docs say to add Kafka partitions before scaling |

Hot partitions deserve a second look. A partition ring spreads series evenly across partitions in expectation. A single series with a high sample rate, or a log stream that is far busier than its siblings, still lands in one partition. Nothing in the ring can see rates, so the control lies elsewhere: per-tenant shard sizes, limits on the active series and ingestion rate per tenant, and splitting hot streams with an extra label.

## What the partition ring costs

The first cost is Kafka, or a Kafka-compatible system. It becomes a required, durable and highly available component of the write path, sized and monitored on its own. Mimir's docs make this explicit: a write succeeds when Kafka commits it, and if Kafka is down, writes fail.

The second is rigidity. Partitions are the unit of parallelism for consumers, so the Kafka partition count bounds how far a cluster can scale before an operator adds Kafka partitions. Removing partitions needs the delayed scale-in procedure, which takes at least the time for data to reach object storage.

The third is the history problem, which the partition ring shares with the token ring. When the number of partitions changes, some series route to a new partition and their older samples stay in the old one. Queriers read every partition in the tenant's subring, and the compactor merges blocks from several ingesters and removes duplicates, so the results stay correct. The cost lands on reads and on compaction, and by my reasoning it grows with how often the partition count changes.

One question I could not settle from the sources is how much of the benefit comes from the partition ring itself and how much from putting Kafka in the middle. The quorum of one on reads and the gapless consumption come from the log. The partition ring's contribution is the decoupling: tokens live on partitions, ownership is a separate map, and instances can come and go without moving any key range. A system with a log but a classic ring over its consumers would keep the first benefit and lose the second. No source I read compares the two directly, so treat that attribution as my reading.

## Sources and how I checked

- Grafana Mimir documentation: hash rings, ingest storage architecture, shuffle sharding, key-value store, ingester component. Retrieved 2 December 2026.
- dskit `ring/` package at commit `30ab744`: `partition_ring.go`, `partition_ring_model.go`, `partition_ring_desc.proto`, `partition_instance_ring.go`, `partition_instance_lifecycler.go`, `spread_minimizing_token_generator.go`, `ring.go`, `replication_strategy.go`, `lifecycler.go`, `model.go`.
- Mimir `main`: `pkg/mimirpb/series_sharding.go` and `fnv.go`, `pkg/distributor/query.go`, `pkg/ingester/ingester_partition_ring.go`, `pkg/ingester/ingester_http.go`.
- Tempo documentation: partition ring, distributor, Kafka and live-store pages. Loki: the Kafka ingestion page and `pkg/distributor`.
- Cortex documentation on shuffle sharding, which carries the same 50-instance example as Mimir.
- Grafana blog posts on Mimir's next-generation architecture.
- Giuseppe DeCandia et al., "Dynamo: Amazon's Highly Available Key-value Store", SOSP 2007. David Karger et al., "Consistent Hashing and Random Trees", STOC 1997.
- My own runs: the dskit partition ring experiments (balance, add and deactivate, shuffle sharding overlap) and the random-token replica-set model, both in the `tech-blogs` folder alongside this post. They are single runs with fixed seeds. They show the shape of the behaviour and are not benchmarks of any production system.
- Assumptions flagged in the text: the 1.5 million series per ingester capacity, the reading of the minimized ingester query set, the gossip-lag consequence and the hot-partition behaviour.
