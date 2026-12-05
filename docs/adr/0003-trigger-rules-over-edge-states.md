# Trigger rules are evaluated over edge states; default is none_failed_min_one_success

Edges leave named output ports. When a Step finishes, it emits one port. Each of its outgoing edges then becomes `fired`, `skipped` or `upstream_failed`, and a target's trigger rule is evaluated over its incoming edge states, not over upstream Step statuses. If a skip spread from Step to Step instead, as the original brief described, a Condition whose branches merge again would wrongly skip the merge.

The default trigger rule is `none_failed_min_one_success`, not Airflow's `all_success`. In a visual editor, multi-input Nodes are nearly always branches merging, and `all_success` would silently skip everything after them. The available rules are `none_failed_min_one_success`, `all_success`, `all_done` and `one_success`.

Failures are handled only by connecting a Node's `error` port. "Continue on error" is an editor shortcut that draws that edge, not a separate engine mode.
