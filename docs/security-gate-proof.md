# Proof that the CI security gate works

To check that the Trivy gate really blocks vulnerable builds, I added an old
package (`Django==2.2.3`) on a throwaway branch and opened a pull request.

- Pull request: #1 (closed without merging)
- CI run: 49524508229
- Result: the `test` job passed, then `Scan image with Trivy` failed with
  **6 CRITICAL** vulnerabilities, all with fixed versions available
  (for example CVE-2019-14234 and CVE-2025-64459).
- The `Log in to GHCR` and `Push image` steps were skipped, so no image was
  published for that commit.

The gate fails on CRITICAL vulnerabilities that have a fix and ignores ones
that do not, since nobody can act on those yet.
