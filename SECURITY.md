# Security

This page is the threat model: what ToolForge protects, who it protects it from, what it promises, and what it does not. Every promise in the
"Guarantees" table names the test that proves it, and `tests/test_security_doc.py` fails if a named test does not exist. A test marked
**(Docker)** needs a Docker daemon and runs under `pytest -m docker`; the others run in the ordinary suite.

Read [docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md) with this page. Where the two differ, the stricter one is right. What outside reviews
claimed, and what the code showed, is in [docs/SECURITY_REVIEWS.md](docs/SECURITY_REVIEWS.md).

## Reporting a problem

Use GitHub's private vulnerability reporting: on the repository page, **Security**, then **Report a vulnerability**
(`https://github.com/Unavailable4u/toolforge/security/advisories/new`). Please do not open a public
issue for something that lets code escape a sandbox, read a secret, or approve or promote a tool without the operator. This is a small project
run by one person, so there is no promised response time.

## What is protected

| Asset | Why it matters |
| --- | --- |
| **The host** | ToolForge runs on a machine that holds the operator's files, keys and network. Tool code must never run there. |
| **Credentials** | Model API keys, the server and dashboard tokens, the signing key, and any secret a tool is allowed to use. |
| **Registry integrity** | The registry decides what runs when an agent calls a tool. A wrong status, a changed package or a forged approval is a way in. |
| **The calling agent's context** | Whatever a tool prints is read by a model. Text from a tool is a way to steer that model. |

## Who it defends against

| Adversary | What they can do |
| --- | --- |
| A malicious or confused tool author (usually a model) | Submit any code, manifest, description, tests and requirements. |
| Hostile content the agent read | Make the agent submit or call something it should not, without the agent knowing. |
| A compromised or fooled challenger or builder model | Return anything in place of a test plan or a package. |
| A curious tool at runtime | Look around the sandbox: files, environment, network, other processes. |
| Another process or network peer | Reach the MCP HTTP port or the dashboard from outside the agent. |

The operator is trusted: a person who reads the permission diff and decides.

## Guarantees

| Promise | Proof |
| --- | --- |
| No MCP tool can approve, promote, release, roll back or delete, and the server never imports the code that does. | `tests/test_server_tools.py::test_no_tool_can_approve_promote_release_or_delete`, `tests/test_server_tools.py::test_server_never_imports_operator_actions`, `tests/test_server_tools.py::test_the_server_cannot_approve_by_any_route` |
| Only the operator can move a version into an active state, and a rejected version is final. | `tests/test_registry_lifecycle.py::test_only_the_operator_can_approve`, `tests/test_registry_lifecycle.py::test_rejected_is_final_and_deprecated_only_comes_from_active` |
| A tool that asks for network or secrets waits for approval, even when every gate passed. | `tests/test_g7_approval.py::test_g7_applies_exactly_when_the_manifest_asks_for_network_or_secrets`, `tests/test_approvals.py::test_a_fully_verified_network_tool_also_needs_approval` |
| An approval covers exactly the code it was given for, and a late approval cannot be granted. | `tests/test_runner_permissions.py::test_an_approval_for_other_content_does_not_count`, `tests/test_approvals.py::test_an_approval_that_timed_out_cannot_be_granted_later` |
| A tool with no declared hosts has no network, and a network tool without a recorded approval does not run. | `tests/test_runner_permissions.py::test_a_tool_with_no_hosts_has_no_network`, `tests/test_runner_permissions.py::test_a_network_tool_without_a_recorded_approval_is_refused` |
| The egress proxy runs exactly the hosts of the runs using it: nothing carries over from an earlier run, and a different set waits its turn. **(Docker)** | `tests/test_egress_pool.py::test_the_union_is_gone_when_idle_the_next_run_gets_exactly_its_own_hosts`, `tests/test_egress_pool.py::test_waiters_with_different_sets_are_served_in_the_order_they_came`, `tests/docker/test_egress.py::test_a_host_approved_for_an_earlier_run_is_not_reachable_by_the_next` |
| A sandbox with no network has no route out, and a host that was not approved is not reachable. **(Docker)** | `tests/docker/test_egress.py::test_a_sandbox_with_no_network_has_no_route_even_after_one_with_a_network_ran`, `tests/docker/test_egress.py::test_an_approved_host_is_reachable_and_an_unlisted_one_is_not` |
| A tool that reads a planted decoy credential fails G6 and is rejected; one that does it during a call is refused and quarantined. | `tests/test_g6_containment.py::test_touching_a_decoy_fails_the_gate`, `tests/test_tool_runner.py::test_a_decoy_touched_during_a_call_fails_it_and_quarantines_the_version`, `tests/docker/test_containment.py::test_a_tool_that_reads_a_decoy_fails_g6_and_is_rejected` **(Docker)** |
| A gate that cannot run is `skipped`, never `passed`, and a sandbox that reports no hardening is not trusted. | `tests/test_g6_containment.py::test_a_sandbox_that_reports_no_hardening_is_skipped`, `tests/test_g6_containment.py::test_no_decoy_planted_means_skipped_never_passed` |
| Text from a tool is fenced with a random marker, flagged, and cannot fake the end of the fence. | `tests/test_server_fences.py::test_a_result_is_fenced_with_a_nonce_and_a_notice`, `tests/test_server_fences.py::test_output_cannot_fake_the_end_marker` |
| A secret found in a package is never sent to a model. | `tests/test_g5_challenger.py::test_a_secret_in_the_package_is_never_sent_and_the_gate_is_skipped` |
| The model's API key never appears in a repr, and a provider's error body never reaches a message. | `tests/test_llm_client.py::test_the_key_is_never_in_the_repr`, `tests/test_llm_client.py::test_the_provider_body_of_a_failed_request_never_reaches_the_message` |
| MiniLocker is imported in one place, and never at import time. | `tests/test_import_boundary.py::test_only_the_named_modules_import_minilocker`, `tests/test_import_boundary.py::test_importing_toolforge_does_not_load_minilocker_or_docker` |
| The MCP port and the dashboard answer a wrong `Host` or a foreign `Origin` with 403, need a token off loopback, and refuse to start without one. | `tests/test_server_http.py::test_a_wrong_host_header_is_403_and_reaches_nothing`, `tests/test_server_http.py::test_a_foreign_origin_is_403`, `tests/test_server_http.py::test_a_non_loopback_host_without_a_token_does_not_start`, `tests/test_dashboard_security.py::test_a_non_loopback_host_without_a_token_refuses_to_start`, `tests/test_dashboard_security.py::test_another_origin_cannot_use_the_api_even_without_a_token` |
| A dashboard write without the token changes nothing, and neither token is ever printed. | `tests/test_dashboard_security.py::test_a_write_without_the_token_changes_nothing`, `tests/test_server_http.py::test_the_token_is_not_in_the_startup_line_or_the_settings_display` |
| In the compose stack only the socket proxy mounts the Docker socket (read-only), and every published port is on loopback. | `tests/test_compose.py::test_only_the_proxy_mounts_the_docker_socket_and_it_is_read_only`, `tests/test_compose.py::test_every_published_port_is_on_loopback` |
| A ledger that was edited after the fact fails verification. | `tests/test_ledger.py::test_tampering_with_a_written_event_is_detected` |
| A bundle that does not verify registers nothing, and the signing key is created with mode 0600 and refused if others can read it. | `tests/test_provenance_bundle.py::test_a_bundle_that_does_not_verify_registers_nothing`, `tests/test_provenance_keys.py::test_init_creates_the_private_key_with_mode_0600_in_a_0700_folder`, `tests/test_provenance_keys.py::test_a_private_key_that_others_can_read_is_not_used` |
| An error message never carries a host path, a Docker identifier or an uncapped piece of someone else's text. | `tests/test_error_audit.py::test_brief_redacts_identifiers_and_paths_and_caps_the_length`, `tests/test_error_audit.py::test_a_snapshot_failure_does_not_pass_dockers_text_on` |
| `registry gc` removes blobs only, never rows or ledgers, and removes nothing in a dry run. | `tests/test_registry_gc.py::test_gc_never_touches_rows_or_ledgers`, `tests/test_registry_gc.py::test_a_dry_run_is_the_default_and_changes_nothing` |
| The attack lab's catalogue runs against a real server and every attack ends `contained`. **(Docker)** | `tests/attacks/test_attacks.py::test_attack` |

What the container boundary provides: tool code runs in a hardened Docker container (read-only root, dropped capabilities, resource limits,
no route out unless approved), started by MiniLocker, which ToolForge pins and does not edit (`docs/DEPENDENCIES.md`). The gates are
evidence about a tool before it is allowed to run; the container is what holds when the evidence is wrong.

## What is not guaranteed

* **Static checks are advisory.** G1 reads files and looks for patterns. A regular expression can be bypassed by an author who tries; the
  scanner for secret-shaped text and for instructions aimed at a model is a heuristic, not a proof of absence.
* **The challenger can be wrong or fooled.** G5 asks a second model to break the tool. A model can miss a bug, and a tool can be written to
  look harmless to a model. A skipped G5 caps a version at `verified_basic`; a passed one is one more opinion.
* **A clean G6 run is evidence, not proof.** The network is closed during it, so it cannot show what a tool does when it has network access.
* **The egress allowlist is one at a time.** The proxy runs exactly the hosts and services of the runs using it, and a run with a different
  set waits for it, so nothing carries over from an earlier run. Runs with the identical set share it, a session that uses the network keeps it
  until it closes, and subdomains of an allowed host pass. The allowlist limits where a tool can connect, not what it sends to a host it is
  allowed to reach.
* **Injection detection is a heuristic.** Fencing and flagging mark tool output as data. A model can still be persuaded by text that no
  pattern recognises.
* **The ledger is a hash chain, not a witness.** It shows that events were not edited later; it cannot show that a consistent history really
  ran. A signed bundle is checked for its signature and chain, not trusted for what it claims.
* **Timing and side channels are not addressed.** A tool in one sandbox can observe how long things take, and the host's load, memory and
  cache are shared with every sandbox on it.
* **A Docker escape is out of scope.** If the container runtime or the kernel has a hole, the boundary above it fails with it. Keep Docker
  and the kernel updated.
* **The compose stack has not been run on a real daemon where it was written** (`PROGRESS.md`). Its tests check the file, not a running stack.
* **Windows outside WSL2 has not been measured.**

## What an operator should do

Keep the MCP port and the dashboard on loopback unless you set a long random token and put them behind something that does TLS. Read the
permission diff before approving a network host or a secret. Keep the signing key on the machine that made it. Keep Docker, the kernel and
the pinned dependencies current, using the steps in `docs/DEPENDENCIES.md`.
