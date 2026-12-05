# Step transitions serialize on the Run row; locks go child → parent

Every transaction that changes a Step's status first takes `SELECT … FOR UPDATE` on its Run row. The Run keeps a `pending_steps` counter, and the transaction that takes it to 0 finalizes the Run. Without this, concurrent completions of parallel leaf Steps each see the other as unfinished under READ COMMITTED, and the Run never finishes. The same race applies to cancel vs complete and timeout vs complete. Claiming does not take the Run lock, so throughput is unaffected. Only the short completion transactions within one Run are serialized.

Across Runs, locks are only ever taken child → parent. No transaction locks a parent Run and then one of its existing Child Runs. As a result, Loops create Child Runs lazily (a finishing child inserts the next one), and cancellation reaches children through asynchronous `cancel_run` jobs, never in the parent's transaction.

Completion is fenced on a per-claim `lease_id`, not on `attempt`. That way, lease expiry and rate-limit deferral can follow their own rules about using up retry budget without weakening the fencing.
