#!/bin/bash
# Serialized size (bytes) of one partial-aggregate state as a function of how many raw rows it summarises (rows from tenant 1).
CH=${CH:-/workspace/ch-bench/clickhouse}
echo -e "n_rows\tuniq\tuniqCombined(default,17)\tuniqCombined(12)\tuniqHLL12\tuniqExact\tquantile(reservoir)\tquantileTDigest\tquantileDD\tsum"
for n in 10 1000 100000 3000000; do
$CH client -q "
WITH t AS (SELECT user_id, latency_ms, bytes FROM cube.events WHERE tenant_id = 1 LIMIT $n)
SELECT $n,
 length(toString(uniqState(user_id))), length(toString(uniqCombinedState(user_id))), length(toString(uniqCombinedState(12)(user_id))),
 length(toString(uniqHLL12State(user_id))),
 length(toString(uniqExactState(user_id))), length(toString(quantileState(0.95)(latency_ms))),
 length(toString(quantileTDigestState(0.95)(latency_ms))), length(toString(quantileDDState(0.01, 0.95)(latency_ms))),
 length(toString(sumState(bytes)))
FROM t FORMAT TSV"
done
