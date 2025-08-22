#!/bin/bash

pkg=$1
ts=$(date +%Y%m%d%H%M%S)

# Create a branch for the recipe
cd spack-repo && git checkout main && git pull && git checkout -b debug-recipe-$pkg-$ts  

# Create and debug the new recipe
cd -
mkdir -p logs
codex exec --sandbox danger-full-access "Try installing and validating ${pkg} and debug the errors iteratively, until it succeeds." 2>&1 | tee logs/debug-recipe-$pkg-$ts.log