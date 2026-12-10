# Nexent model profile source catalog

The single `catalog.json` is the complete combined v1 catalog published by
[models.dev](https://models.dev/catalog.json). It contains both canonical models
and provider-hosted model definitions. `manifest.toml` records the pinned
official [SDK release](https://www.npmjs.com/package/@opencode-ai/models/v/0.0.160)
(`0.0.160`, generated 2026-12-09), archive and payload digests, and the selected
keys that are visible to profile configuration.

A wheel build fetches the official release and extracts its generated JSON
string without executing JavaScript. A failed download or integrity check falls
back to the checked-in copy, whose digest must also match the lock. Both paths
produce one identical packaged JSON file. Editable installs and source checkouts
use the locked copy directly. Discovery and migration read the published
provider metadata from this same file.

`compatibility.toml` contains reviewed differences from the previous profile
inventory that must continue to apply in Nexent, including retained upstream
IDs and existing capability domains. Narrow overrides keep the same effective
capabilities for old selections. The TokenPony provider is maintained by Nexent
and retains its separate provenance. Model metadata is a reference, not a verified support list.

To update the catalog, select a published SDK version, verify its archive and
JSON digests, and update the lock and fallback together. Review exact selected
IDs, canonical relationships, limits, and parameter rules. Run the inventory,
profile, migration, and request-contract suites before releasing updated data.
Existing outlets use the versioned configuration saved with the outlet.

## Nexent supplements and complete catalog loading

`resolver.load_source_catalog()` reads source facts only.
`resolver.load_profile_catalog()` additionally validates `rules/manifest.toml`,
reads exact Nexent supplement declarations and publishes immutable atomic views.
The manifest pins each supplement file's digest separately from upstream data.

Exact provider-model supplements bind the declared reasoning controls to registered
OpenAI Chat request fields. They preserve each source's effort enum and budget
bounds, keep unknown bounds unknown, and do not add numeric defaults. Alibaba
China and SiliconFlow toggles use `/enable_thinking`; Volcengine and DeepSeek
use `/thinking/type` through `thinking_toggle_v1`. Effort uses
`/reasoning_effort`, and the declared numeric budget uses `/thinking_budget`.
The separate `alibaba-cn/qwen3.5-plus` rule retains its earlier explicit defaults
and maximum-output declaration. Every known combination is tested through
composition and request rendering; that is not real-provider qualification.

Keep upstream data unchanged. Put model rules under `rules/models/` and provider
or exact provider-model rules under `rules/providers/`; update their manifest
hashes when editing. Use the optional `json_fields` table only for JSON-only
values such as explicit null, never as a string alias or arbitrary path patch.

## Nexent experience precedence

Outlet previews apply each source followed by its Nexent preferences, in
model, provider, exact hosted-model order. Exact hosted facts therefore override
less specific model preferences; exact hosted preferences apply last. Higher layers replace a parameter's
complete declaration, a named implementation binding or an instruction strategy;
unmentioned keys inherit. Capability changes retain their evidence and previous
values. Permitted user values are applied last; fixed values, schema constraints,
conditions, registered references and protected request paths remain validated.

Composer `profile_policy_composer_v8` participates in catalog revisions. Saving
revalidates the same draft before freezing the outlet; connection checks run after
saving. Existing outlets continue using their stored snapshot without recomposition.


## Custom-provider thinking policy

A custom OpenAI Chat provider with declared reasoning support receives a compatible
`enable_thinking` toggle when neither a toggle nor an effort-off declaration is
saved. This is configuration freedom, not a claim that a remote service honors it.
Explicit provider bindings and operator-selected formats retain their paths.
Nexent supplements use `/reasoning/can_disable` for confirmed shutdown capability;
`false` prevents the fallback, while absence is distinct from an always-on claim.
Older outlets receive only this bounded control completion and explicit shutdown
restriction; credentials, identity, context and other saved facts are preserved.

Model-level OpenAI-compatible preferences declare effort controls for exact models
with pinned evidence. Hosted controls replace incompatible inherited reasoning
parameters, including an explicitly empty control set. Provider-specific budget
fields are not added to generic model preferences; operators retain the existing
manual request-parameter editor for other fields. Existing saved outlets are not
recomposed when these preferences change. Migration review is a one-time event:
a positive stored reviewed revision remains confirmed after ordinary edits, while
confirmation itself still checks the current revision and administrator permission.
