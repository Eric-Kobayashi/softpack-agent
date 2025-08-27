# Repository Guidelines

This guide for creating and debugging Spack packages. Follow these steps exactly; the creation and debugging flows can call each other when needed.

## Project Structure
- `spack-repo/`: Local Spack repo (packages under `spack-repo/packages/<name>/package.py`).
- `helpers.sh`: Utilities used by both workflows: `official_fetch`, `pypi_create`, `download_spack_logs` (run `source helpers.sh`).
- `example-recipes/`: Patterns to follow for recipe layout and fields.

## Create Guide (Creator)
1) If the package is in our spack-repo, you can start with modifying it straight away.
2) If the package does not exists in our spack-repo, and exists on PyPI, you can create a new recipe for it by `source ./helpers.sh && pypi_create {pypi_name}`.
3) If the package does not exists in our spack-repo, but exists in the official Spack repo and does not exists on PyPI or is not a python package, fetch it to our repo before modifying: `source ./helpers.sh && official_fetch {pkg}`.
4) In all other cases, create a recipe from the URL/tags: find a release tarball (e.g., `<url>/releases`), then `spack create --skip-editor -b <tar.gz-url>` and complete the recipe following `example-recipes/` patterns.
5) If no releases: from the repo URL run `source ./helpers.sh && get_latest_commit {repo_url}`, then add `version("YYYYMMDD", commit="<full_commit_hash>")` using the commit date as the version id.
6) Normalize names: Python `py-`, R `r-`, others as-is. Use full commit hashes; gate optional deps with variants; apply version guards with `when`.
7) For adding new versions to an existing recipe, you can use `spack versions {pkg}` to get the latest version, then `spack checksum -b {pkg}` to get the checksum, and add the version to the recipe.
8) Always follow the below Debugging Workflow to install and validate the package, do not ask for confirmation.

## Debugging Workflow (Debugger)
1) Install directly: `spack install {pkg}` (don’t pre-concretize).
2) If debugging an environment via URL: `source ./helpers.sh && download_spack_logs <url>`.
3) On failure: read logs, fix the recipe, retry install. Never kill other Spack processes if DB is locked; wait or time out.
4) On success: capture install hash, set `install_hash_short` to first 7 chars, then validate:
   `singularity exec --bind /mnt/data /home/ubuntu/spack.sif bash -c "source <(/opt/spack/bin/spack load --sh /{install_hash_short}); {script}"`
   - R script: `Rscript -e "library({pkg})"`
   - Python script: commonly `python -c "import {pkg}"` (confirm from homepage/PyPI)
5) If validation fails: `spack uninstall -y --all --dependents {(py-/r-)pkg}`, fix, reinstall, revalidate.
6) If dependencies or versions are missing, follow the above Creator workflow to add or edit recipes, then continue debugging.
7) When validated, commit related changes with a clear summary.
5) Else create from URL/tags: find a release tarball (e.g., `<url>/releases`), then `spack create --skip-editor -b <tar.gz-url>` and complete the recipe following `example-recipes/` patterns.
6) If no releases: from the repo URL run `source ./helpers.sh && get_latest_commit {repo_url}`, then add `version("YYYYMMDD", commit="<full_commit_hash>")` using the commit date as the version id.
7) Normalize names: Python `py-`, R `r-`, others as-is. Use full commit hashes; gate optional deps with variants; apply version guards with `when`.
8) Always follow the below Debugging Workflow to install and validate the package, do not ask for confirmation.

## Debugging Workflow (Debugger)
1) Install directly: `spack install {pkg}` (don’t pre-concretize). Spack installation may take very long time, please be patient.
2) If debugging an environment via URL: `source ./helpers.sh && download_spack_logs <url>`.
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
- When generate recipes, set all optional dependencies as variants and set their defaults to false
- Avoid using patch files, use filter_file(..., string=True) in the patch function
- For dependency that is only needed for a newer or an older version, add version restrains such as `when="@X:"` in the depends_on string. 
- Similarly for a patch that is only needed because of a certain version - use `when` argument or decorator. This is important to make recipes compatiabile with all versions
- Always use full commit hashes in recipes
- Follow patterns from `example-recipes/` directory
- Include basic tests for non-R packages:
```python
@run_after("install")
def install_test(self):
    with working_dir("spack-test", create=True):
        # Add appropriate test script (e.g., Python import)
        pass
```

## Other Guidelines
- Only change recipe files in spack-repo/, do not edit other files in the current repo. Except You can also use /tmp for testing.
- the spack-repo repository has a pre-commit hook that checks for if the package has been installed and will fail if it has not, please do not use --no-verify to override this.
