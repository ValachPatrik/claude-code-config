# CI and builds

Evidence for the `verifying-work` skill.

## Reproducing CI locally reproduces its blind spots too

Running the workflows by hand, when a PR starts no CI run. Four things that made results wrong before they made them right:

- **Honour the `paths:` filters.** A PR touching no backend Python starts no backend
  job. Eight PRs came to 31 real jobs, not 72, and "all checks pass" would have
  described jobs that never existed.
- **Check the workflow file exists on that branch.** Two of nine were added by the stack
  under test, so they cannot run below the PR that adds them. I claimed one on two PRs
  where its yaml is absent.
- **Clean ignored generated files between checkouts.** Git leaves them; a later branch's
  generated import then breaks an earlier branch's build. That nearly went out as two
  build failures that do not exist.
- **Never run frontend suites in a tree with a live dev serve.** the lint command regenerates
  files the running app reads; the build command clobbers the build cache
  it is reading. Use a throwaway clone.

And record the **sha** with every result: branches move whenever a stack rebases, and a
result without a sha cannot be told from a stale one.

Further rules, each with its evidence:

- **A local rebuild is not a CI build.** The frontend framework caches its server-action key in its build cache, so two
  local builds kept every action id stable while every clean CI build renamed all of them. That
  is the bug that broke open tabs on each deploy, and it was invisible locally. When the
  question is what changes from one build to the next, build from a clean output dir the way CI
  does (`rm -rf .next` first), or the cache answers instead of the build.
- **Confirm the edit landed before comparing before and after.** A `sed` meant to change an
  actions file matched nothing, twice, and the "same ids after a code change" comparison came
  back true, having compared a build with itself. After any scripted edit that a
  measurement depends on, check `git diff --stat` is non-empty, and that the changed text is in
  the build output, before reading the result.
- **Stale build output is not my failure.** Four branches reported identical typecheck errors
  that looked like a broken base. They came from generated output for a package nobody in that
  branch had built, which the typechecker reads alongside the real thing. `main` failed the
  same way. Clear generated artefacts before believing an error you did not cause — and when
  every branch fails identically, suspect the harness before the code.
