#!/bin/bash

pkg=$1
url=$2
ts=$(date +%Y%m%d%H%M%S)

# Create a branch for the recipe
# cd spack-repo && git checkout main && git pull && git checkout -b add-recipe-$pkg-$ts
cd spack-repo && git checkout -b add-recipe-$pkg-$ts

# Create and debug the new recipe
cd -
mkdir -p logs
codex exec --sandbox danger-full-access "Create a new recipe for $pkg from $url" 2>&1 | tee logs/add-recipe-$pkg-$ts.log