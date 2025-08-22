# Repository Guidelines

This guide for creating and debugging Spack packages. Follow these steps exactly; the creation and debugging flows can call each other when needed.

## Project Structure
- `spack-repo/`: Local Spack repo (packages under `spack-repo/packages/<name>/package.py`).
- `helpers.sh`: Utilities used by both workflows: `official_fetch`, `pypi_create`, `download_spack_logs` (run `source helpers.sh`).
- `example-recipes/`: Patterns to follow for recipe layout and fields.

## New Package Workflow (Creator)
1) Check existence: `spack info {(py-/r-)pkg}`. If a specific version is requested, verify it here.
2) If recipe exists but lacks versions: `spack versions {(py-/r-)pkg}` then `spack checksum -b {(py-/r-)pkg}` and add versions. 
3) If the recipe isn’t in `spack-repo/packages`, fetch it: `source ./helpers.sh && official_fetch {(py-/r-)pkg}`.
3) If Python and on PyPI: `source ./helpers.sh && pypi_create {pypi_name}`.
4) Else create from URL/tags: find a release tarball (e.g., `<url>/releases`), then `spack create --skip-editor -b <tar.gz-url>` and complete the recipe following `example-recipes/` patterns.
5) If no releases: from the repo URL run `source ./helpers.sh && get_latest_commit {repo_url}`, then add `version("YYYYMMDD", commit="<full_commit_hash>")` using the commit date as the version id.
6) Normalize names: Python `py-`, R `r-`, others as-is. Use full commit hashes; gate optional deps with variants; apply version guards with `when`.
7) Handoff to Debugger to install and validate.

## Debugging Workflow (Debugger)
1) Install directly: `spack install {(py-/r-)pkg}` (don’t pre-concretize).
2) If debugging an environment via URL: `source ./helpers.sh && download_spack_logs <url>`.
3) On failure: read logs, fix the recipe, retry install. Never kill other Spack processes if DB is locked; wait or time out.
4) On success: capture install hash, set `install_hash_short` to first 7 chars, then validate:
   `singularity exec --bind /mnt/data /home/ubuntu/spack.sif bash -c "source <(/opt/spack/bin/spack load --sh /{install_hash_short}); {script}"`
   - R script: `Rscript -e "library({pkg})"`
   - Python script: commonly `python -c "import {pkg}"` (confirm from homepage/PyPI)
5) If validation fails: `spack uninstall -y --all --dependents {(py-/r-)pkg}`, fix, reinstall, revalidate.
6) If dependencies or versions are missing, invoke Creator to add or edit recipes, then continue debugging.
7) When validated, commit related changes with a clear summary.

## Recipe Guideline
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
