#!/bin/bash

pkg=$1
url=$2
agent="cursor-agent"

# Create a branch for the recipe
cd spack-repo && git pull && git checkout -b add-recipe-$pkg

# Create and debug the new recipe
$agent "Create a new recipe for $pkg from $url"