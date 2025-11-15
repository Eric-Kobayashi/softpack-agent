# Repository Guidelines

This guide for creating and debugging Spack packages. Follow these steps exactly; the creation and debugging flows can call each other when needed. **Important: Under no circumstances should you ask for confirmation or preference for further actions from the user for any action, there is no user interaction, because you are running inside an automated pipeline. Always make the changes that you suggest and proceed.**

## Project Structure
- `spack-repo/`: Local Spack repo (packages under `spack-repo/packages/<name>/package.py`).
- `helpers.sh`: Utilities used by both workflows: `official_fetch`, `pypi_create`, `download_spack_logs` (run `source helpers.sh`).
- `example-recipes/`: Patterns to follow for recipe layout and fields.

## Creation Workflow (Creator)
1) If the package is in our spack-repo, you can start with modifying it straight away.
2) If the package does not exists in our spack-repo, and exists on PyPI, you can create a new recipe for it by `source ./helpers.sh && pypi_create {pypi_name}`.
3) If the package does not exists in our spack-repo, but exists in the official Spack repo and does not exists on PyPI or is not a python package, fetch it to our repo before modifying: `source ./helpers.sh && official_fetch {pkg}`.
4) In all other cases, create a recipe from the URL/tags: find a release tarball (e.g., `<url>/releases`), then `spack create --skip-editor -b <tar.gz-url>` and complete the recipe following `example-recipes/` patterns.
5) If no releases: from the repo URL run `source ./helpers.sh && get_latest_commit {repo_url}`, then add `version("YYYYMMDD", commit="<full_commit_hash>")` using the commit date as the version id.
6) Normalize names: Python `py-`, R `r-`, others as-is. Use full commit hashes; gate optional deps with variants; apply version guards with `when`.
7) For adding new versions to an existing recipe, you can use `spack versions {pkg}` to get the latest version, then `spack checksum -b {pkg}` to get the checksum, and add the version to the recipe. Do NOT remove any existing versions, or flag them as deprecated.
8) Always follow the below Debugging Workflow to install and validate the package, do not ask for confirmation.

## Debugging Workflow (Debugger)
1) Install directly: `spack install {pkg}` (don’t pre-concretize). Spack installation may take very long time, especially for cuda related packages (more than 12 hours), please be patient.
2) If debugging an environment via URL: `source ./helpers.sh && download_spack_logs <url>`.
2a) If the environment failed because of concretization error, read the spack.specs section in the singularity.def file in the log folder and try to concretize the environment by adding one package at a time to a local spack environment using `spack env create`, until you see a failure. This way it gives you better idea of what package is causing the conflict. 
2b) Additionally for concretization error, if a single dependency requirement (e.g., `numpy@2:`) conflicts with other packages in the environment, prefer adapting the incompatible dependents to support the newer dependency instead of downgrading the requester. Concretely: relax or update dependency bounds, add `when`-guarded `depends_on` entries, and apply minimal compatibility edits (via `filter_file(..., string=True)`) so the dependents work with the newer version, then retry concretization.
3) On failure: read logs, fix the recipe, retry install. Never kill other Spack processes if DB is locked; wait or time out.
4) On success: capture install hash, set `install_hash_short` to first 7 chars, then validate:
   `singularity exec --bind /mnt/data /home/ubuntu/spack.sif bash -c "source <(/opt/spack/bin/spack load --sh /{install_hash_short}); {script}"`
   - R script: `Rscript -e "library({pkg})"`
   - Python script: commonly `python -c "import {pkg}"` (confirm from homepage/PyPI)
5) If validation fails: `spack uninstall -y --all --dependents {(py-/r-)pkg}`, fix, reinstall, revalidate.
6) If dependencies or versions are missing, follow the above Creator workflow to add or edit recipes, then continue debugging.
7) When validated, commit related changes with a clear summary.

## Recipe Guidelines
- The prompt will usually tell whether the package exists on our spack-repo, PyPI, or the official builtin Spack repo. If not, use these URLs (same as the backend sources):
  - PyPI (use original package name, URL-encoded): `https://pypi.org/pypi/{encodeURIComponent(original_pkg_name)}/json`
  - Official builtin Spack repo (use canonical package name): `https://api.github.com/repos/spack/spack-packages/contents/repos/spack_repo/builtin/packages/{canonical_pkg_name}/package.py?ref=78f95ff38d591cbe956a726f4a93f57d21840f86`
  - Our spack-repo (use canonical package name): `https://api.github.com/repos/wtsi-hgi/spack-repo/contents/packages/{canonical_pkg_name}/package.py`

- Normalize package names based on type:
  - Python packages: prepend "py-" to package_name
  - R packages: prepend "r-" to package_name
  - Other packages: use package_name as-is
- When generate recipes, do not set any variants or use all optional dependencies, if a dependency is optional, judge based on the homepage or the documentation whether it is essential or not and set it as a dependency only if it is essential.
- Avoid using patch files, use filter_file(..., string=True) in the patch function
- For dependency that is only needed for a newer or an older version, add version restrains such as `when="@X:"` in the depends_on string. 
- Similarly for a patch that is only needed because of a certain version - use `when` argument or decorator. This is important to make recipes compatiabile with all versions
- Follow patterns from `example-recipes/` directory
- Include basic tests for non-R packages:
```python
@run_after("install")
def install_test(self):
    with working_dir("spack-test", create=True):
        # first check on its homepage whether it has a command line tool, for instance:
        # `luca --help` for py-luca
        # if it doesn't, fall back to a basic import test (e.g., Python import):
        # python("-c", "import schemdraw")
```
**IMPORTANT: the install_test must be GENUINE, WITHOUT any workarounds or hacks such as skipping the test if it fails, it must be a real command that can be run by the user.**

## Other Guidelines
- Only change recipe files in spack-repo/, do not edit other files in the current repo. Except You can also use /tmp for testing.
- the spack-repo repository has a pre-commit hook that checks for if the package has been installed and will fail if it has not, please do not use --no-verify to override this.
- Only pull package recipes from builtin Spack repo when it is necessary to modify it (for example if a version is not available, or there is a patch that is needed) - unmodified official Spack repo recipes will be used by Spack automatically if it is not in our custom repo.

