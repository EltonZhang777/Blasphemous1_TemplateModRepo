# Validate generated Mod pull requests on every target branch

## Status

Accepted

This decision locally amends [ADR-0002](0002-mod-ci-and-release-baseline.md) where it states that generated repositories validate pull requests targeting `main`. The rest of the Windows .NET 10 build and release baseline remains accepted.

## Context

The generated Build workflow previously combined pull-request validation with the `main` push build and recognized only pull requests targeting `main`. A generated Mod repository can use other integration branches, so the old trigger surface could skip pull-request validation without making that omission visible. Mixing untrusted pull-request validation with a push build also made the event and permission boundaries less explicit.

GitHub-hosted validation of untrusted pull-request code must not receive repository secrets or publishing authority. The two required validation concerns, building and formatting, also need independent results so either failure remains visible.

## Decision

- Ship `validate-pr.yml` as an Overlay file and register it in the Generator Command's explicit inventory. Do not add it to the meta-repository's root workflows.
- Trigger the generated workflow only from `pull_request` for `opened`, `synchronize`, and `reopened`. Include every valid target branch and draft pull requests, with no branch, path, or ignore filters.
- Use the ordinary `pull_request` event, never `pull_request_target`. Grant only `contents: read`, reference no secrets, and provide no publishing, deployment, artifact, `workflow_run`, or other cross-workflow authority.
- Define exactly two independent jobs, `build-and-test` and `formatting`, with no `needs` relationship or shared artifacts.
- In `build-and-test`, resolve the generated solution and project, restore, build in Release with `DeployToGame=false`, and run the Automated Test Project. Keep the existing Mod Package target in the successful Release build rather than adding a separate package check.
- In `formatting`, resolve the generated solution and project, enforce CRLF for tracked C# files, restore, and verify whitespace and style without changing files.
- Keep `windows-latest`, .NET 10, PowerShell, solution resolution, formatting commands, and the existing action allowlist unchanged.
- Keep `build.yml` as the validation workflow for pushes to `main`, but remove its pull-request trigger. Keep tag, release, NuGet, Discord, package-content, and game-deployment behavior unchanged.
- Validate the Overlay copy and a real generated copy through the same structural workflow contract. Test effective triggers, filters, permissions, job independence, dependencies, commands, and generated file presence rather than comments or unrelated text.
- Document semantic migration rather than byte identity. Existing safe checks and jobs may remain, but a same-name conflict requires a proposed merge and explicit approval rather than silent replacement.
- Do not change branch protection, required checks, merge queues, secrets, or repository governance automatically.

## Considered Options

- **Keep pull-request validation limited to `main`**: Rejected because valid work on other target branches would remain silently unchecked.
- **Use `pull_request_target` to centralize validation**: Rejected because privileged context is unnecessary for validation and increases the security boundary for untrusted code.
- **Keep one combined job**: Rejected because formatting and build failures would not produce independent results.
- **Add branch, path, or draft filters**: Rejected because documentation-only, configuration-only, and draft changes need the same validation surface.
- **Put the workflow in the meta-repository root**: Rejected because the contract belongs to generated Mod repositories rather than applying to this repository's own pull requests.

## Consequences

Generated repositories expose validation for every pull-request target branch and report build and formatting outcomes independently. The tradeoff is duplicated checkout, .NET setup, and solution resolution across two jobs, accepted to preserve independence.

Pull-request checks are read-only and deployment-free, while `main` pushes retain the Build workflow and release publication keeps its existing isolated triggers and permissions.

The new checks are not automatically required by branch protection. A generated repository owner who wants them to block merges must update governance separately after observing the hosted check names.

Migration must compare behavior rather than file identity. Additional safe jobs can coexist, while same-name replacement requires an approved merge that preserves the all-target, explicit-event, draft-inclusive, read-only, independent validation boundary.

Static tests and real generation prove the repository contract, but they do not prove that GitHub hosted a successful pull-request event. A real pull request targeting a non-`main` branch remains the eventual external smoke evidence.
