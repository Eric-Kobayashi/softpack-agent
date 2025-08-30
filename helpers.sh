official_fetch() {
    local pkg="$1"
    local replace_pkg="${pkg//-/_}"
    local src_dir="$HOME/work/spack-packages/repos/spack_repo/builtin/packages/$replace_pkg"
    local dest_dir="$HOME/spack-repo/packages/$pkg"
    echo "official_fetch: pkg='$pkg' src='$src_dir' dest='$dest_dir'"
    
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
    echo "official_fetch: copied recipe and patches to '$dest_dir'"
    
    # Comment out specific depends_on lines in the copied package.py file
    sed -i 's/depends_on("c", type="build")/# depends_on("c", type="build")/g' "$dest_dir/package.py"
    sed -i 's/depends_on("cxx", type="build")/# depends_on("cxx", type="build")/g' "$dest_dir/package.py"
    sed -i 's/depends_on("fortran", type="build")/# depends_on("fortran", type="build")/g' "$dest_dir/package.py"
    sed -i 's/: EnvironmentModifications//g' "$dest_dir/package.py"
    # Remove checked_by from license lines while preserving the final parenthesis
    sed -i 's/license(\([^)]*\), *checked_by=[^)]*)/license(\1)/g' "$dest_dir/package.py"
    # Remove lines starting with 'from spack_repo.builtin'
    sed -i '/^from spack_repo.builtin/d' "$dest_dir/package.py"
    echo "official_fetch: post-processed package.py"
}

pypi_create() {
    local pkg=$1
    echo "pypi_create: pkg='$pkg'"
    reset_pypi_create
    echo "pypi_create: running PyPackageCreator.py"
    cd ~/r-spack-recipe-builder && ./PyPackageCreator.py -f $pkg
    mv -f ~/r-spack-recipe-builder/packages/py-* ~/spack-repo/packages/
    echo "pypi_create: moved generated recipes to '~/spack-repo/packages/'"
}

reset_pypi_create() {
    echo "reset_pypi_create: cleaning previous outputs and empty package dirs"
    rm -rf ~/r-spack-recipe-builder/packages/*
    for dir in ~/spack-repo/packages/*; do                                                                 
        if [ ! -e "$dir/package.py" ]; then
            rm -rf "$dir"
            echo "$dir removed" 
        fi
    done
    echo "reset_pypi_create: done"
}

download_spack_logs() {
    local url="$1"
    echo "download_spack_logs: url='$url'"
    
    if [ -z "$url" ]; then
        echo "Usage: download_spack_logs <url>"
        echo "Example: download_spack_logs 'https://apps.hgi.sanger.ac.uk/softpack/environments?envId=groups%2Fhgi%2Fpy-tre-all-1'"
        return 1
    fi
    
    # Extract environment string from URL (robustly get envId regardless of param order)
    local env_str=$(echo "$url" | sed -n 's/.*[?&]envId=\([^&]*\).*/\1/p')
    # Decode encoded path separators (handle both %2F and %2f)
    env_str=$(echo "$env_str" | sed -E 's/%2[Ff]/\//g')
    
    # Extract version
    local version=$(echo "$env_str" | rev | cut -d'-' -f1 | rev)
    
    # Create failed environment path
    local failed_env=$(echo "$env_str" | sed "s/-${version}$/\/${version}/")
    
    echo "Environment string: $env_str"
    echo "Version: $version"
    echo "Failed environment path: $failed_env"
    
    # Clean up existing logs directory
    echo "Cleaning up existing logs directory..."
    logid=$(uuidgen)
    logdir="/tmp/spack-logs-$logid"
    mkdir -p "$logdir"
    
    # Try multiple likely S3 prefixes to find where logs are stored
    echo "Probing S3 for logs..."
    base_prefix="s3://spack/builds"
    candidates=(
        "$base_prefix/${failed_env}/logs/"
        "$base_prefix/${failed_env}/"
        "$base_prefix/${failed_env}-scripts/logs/"
        "$base_prefix/${failed_env}-scripts/"
        "$base_prefix/${env_str}/logs/"
        "$base_prefix/${env_str}/"
    )

    found_prefix=""
    for p in "${candidates[@]}"; do
        echo "Checking $p"
        if [ -n "$(aws s3 ls "$p")" ]; then
            found_prefix="$p"
            break
        fi
    done

    if [ -z "$found_prefix" ]; then
        echo "No logs found under any of the expected prefixes. Tried:"
        for p in "${candidates[@]}"; do
            echo "  - $p"
        done
        return 2
    fi

    echo "Found logs at: $found_prefix"
    echo "Downloading logs from S3..."
    aws s3 cp "$found_prefix" "$logdir" --recursive
    
    echo "Logs downloaded to $logdir directory"
    echo "download_spack_logs: done"
}

get_latest_commit() {
    url=$1  
    echo "get_latest_commit: url='$url'"
    uuid=$(uuidgen)
    cwd=$(pwd)
    git clone $url /tmp/scratch-$uuid
    echo "get_latest_commit: cloned to '/tmp/scratch-$uuid'"
    cd /tmp/scratch-$uuid
    COMMIT=$(git log -1 --format='%H')
    DATE=$(git log -1 --format='%cd' --date=format:'%Y%m%d')
    echo "add the following to the recipe:"
    echo "version(\"$DATE\", commit=\"$COMMIT\")"
    cd $cwd
    rm -rf /tmp/scratch-$uuid
}