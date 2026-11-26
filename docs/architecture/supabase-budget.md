# Supabase free-tier budget (P0)

The published Free plan includes 500 MB database per project, shared CPU and 500 MB RAM, 50,000 MAU, 5 GB uncached and separately 5 GB cached egress, 1 GB storage, and 500,000 Edge invocations. Free projects can pause after a week of inactivity. No assumption of dedicated compute, automatic backups, or that unused cached egress offsets uncached requests. [Plan limits](https://supabase.com/pricing) [Billing and quotas](https://supabase.com/docs/guides/platform/billing-on-supabase) [Edge pricing](https://supabase.com/docs/guides/functions/pricing)

Planning model, not measured usage. Per active installation monthly allow 20 identity calls (2 KB each), 60 Community calls (16 KB each), 10 catalog calls (24 KB each), plus 25% egress headroom. Maximum 1.55 MB uncached and 90 invocations per installation at that modeled load.

| Monthly active installations | Calls | Uncached egress estimate |
|---:|---:|---:|
| 100 | 9,000 | 155 MB |
| 1,000 | 90,000 | 1.55 GB |
| 3,000 | 270,000 | 4.65 GB |

Egress is the modeled constraint. At 70% of organization quota, review feed payload and cache effectiveness before rollout expansion. Reserve 40% database budget for indexes, growth and operational variance until representative row sizes and retention are measured. Catalogs use bounded cache lifetime and conditional reads. Do not host binaries or metadata on Supabase. No client telemetry. P3 and P6 replace assumptions with local/staging request counts, byte sizes, quotas and retention evidence. Outage and denial are separate states. Never enable an online write solely because an installation was previously verified.

P3 detail: successful Edge status checks are cached for up to 15 minutes while the app is active. Enrollment uses one challenge and one exchange; rotation adds one request at its boundary. A daily 30-minute user can exceed the original 20-call identity model. At 2 KB per identity response, 60 calls add 100 KB with headroom compared with the initial model (approximately 1.65 MB per active installation overall). Four hours daily could require around 480 status requests per month before other operations, so invocation quotas may bind for frequent users. Verify active-time mixes in staging before rollout. The local tests prove bounded retries and no status call per UI request, not measured hosted consumption.
