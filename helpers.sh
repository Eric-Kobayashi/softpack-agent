official_fetch() {
    local pkg="$1"
    local replace_pkg="${pkg//-/_}"
    local src_dir="$HOME/work/spack-packages/repos/spack_repo/builtin/packages/$replace_pkg"
    local dest_dir="$HOME/spack-repo/packages/$pkg"
    
    # Navigate to the spack directory and pull the latest changes
    cd "$HOME/work/spack-packages" || return
    git checkout 78f95ff38d591cbe956a726f4a93f57d21840f86

    if [ ! -f "$src_dir/package.py" ]; then
        echo "No official recipe found in spack-packages repo for $pkg"
        return 1
    fi

    # Ensure the destination directory exists
    mkdir -p "$dest_dir"
    
    # Copy the package.py file and any .patch files
    cp "$src_dir/package.py" "$dest_dir/"
    cp "$src_dir/"*.patch "$dest_dir/" 2>/dev/null
    
    # Comment out specific depends_on lines in the copied package.py file
    sed -i 's/depends_on("c", type="build")/# depends_on("c", type="build")/g' "$dest_dir/package.py"
    sed -i 's/depends_on("cxx", type="build")/# depends_on("cxx", type="build")/g' "$dest_dir/package.py"
    sed -i 's/depends_on("fortran", type="build")/# depends_on("fortran", type="build")/g' "$dest_dir/package.py"
    sed -i 's/: EnvironmentModifications//g' "$dest_dir/package.py"
    # Remove checked_by from license lines while preserving the final parenthesis
    sed -i 's/license(\([^)]*\), *checked_by=[^)]*)/license(\1)/g' "$dest_dir/package.py"
    # Remove lines starting with 'from spack_repo.builtin'
    sed -i '/^from spack_repo.builtin/d' "$dest_dir/package.py"
}

pypi_create() {
    local pkg=$1
    reset_pypi_create
    cd ~/r-spack-recipe-builder && ./PyPackageCreator.py -f $pkg
    mv ~/r-spack-recipe-builder/packages/py-* ~/spack-repo/packages/
}

reset_pypi_create() {
    rm -rf ~/r-spack-recipe-builder/packages/*
    for dir in ~/spack-repo/packages/*; do                                                                 
        if [ ! -e "$dir/package.py" ]; then
            rm -rf "$dir"
            echo "$dir removed" 
        fi
    done
}