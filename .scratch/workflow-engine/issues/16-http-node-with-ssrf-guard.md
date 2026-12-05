# 16: HTTP Node with the SSRF guard

**What to build:** Authors call external APIs with an HTTP Node, safely. Every outbound request goes through the strict SSRF guard. The harness gains a scripted external HTTP server, which only the test policy allows through.

**Blocked by:** 13 (Engine tracer bullet), 11 (Expressions and Templates)

**Status:** ready-for-agent

- [ ] The HTTP Node supports method, URL, headers, body, a `select` Expression and `fail_on_status` (default true)
- [ ] The guard resolves DNS itself, rejects every blocked IPv4/IPv6 range (IPv4-mapped addresses unwrapped), connects to the checked IP with the original Host and SNI, and allows only http and https on ports 80/443
- [ ] Redirects are followed by hand, at most 5, each re-checked; a redirect to `169.254.169.254` fails with `ssrf_blocked`
- [ ] Responses over 5 MB fail with `response_too_large`; `select` is applied before the 256 KB output limit
- [ ] With `fail_on_status` false, a non-2xx response is a success with the status in the output
- [ ] No configuration can loosen the guard; only the test fixture injects an allowlist for the scripted server
