import asyncio
import subprocess
import os
import tempfile
import shutil
from datetime import datetime
from typing import Optional
from pathlib import Path

from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, HttpUrl

app = FastAPI(
    title="Softpack Agent API",
    description="AI-powered Spack recipe creation and debugging backend",
    version="0.1.0"
)

class RecipeRequest(BaseModel):
    package_name: str
    source_url: HttpUrl
    description: Optional[str] = None

class RecipeResponse(BaseModel):
    task_id: str
    status: str
    message: str
    log_file: Optional[str] = None

class TaskStatus(BaseModel):
    task_id: str
    status: str
    message: str
    log_file: Optional[str] = None
    completed_at: Optional[str] = None

# In-memory storage for task status (in production, use a proper database)
task_status = {}

def run_codex_command(command: str, log_file: str) -> tuple[bool, str]:
    """Run codex command and capture output"""
    try:
        # Ensure logs directory exists
        os.makedirs("logs", exist_ok=True)
        
        # Run the codex command
        result = subprocess.run(
            ["codex", "exec", "--sandbox", "danger-full-access", "--model", "gpt-5.1-codex", command],
            capture_output=True,
            text=True,
            cwd=os.getcwd()
        )
        
        # Write output to log file
        with open(log_file, "w") as f:
            f.write(f"Command: {command}\n")
            f.write(f"Return code: {result.returncode}\n")
            f.write("STDOUT:\n")
            f.write(result.stdout)
            f.write("\nSTDERR:\n")
            f.write(result.stderr)
        
        return result.returncode == 0, result.stdout + result.stderr
    
    except Exception as e:
        error_msg = f"Failed to run codex command: {str(e)}"
        with open(log_file, "w") as f:
            f.write(f"Error: {error_msg}\n")
        return False, error_msg

async def create_recipe_task(task_id: str, package_name: str, source_url: str, description: Optional[str] = None):
    """Background task for creating a recipe"""
    log_file = f"logs/create-recipe-{task_id}.log"
    
    # Update task status
    task_status[task_id] = {
        "status": "running",
        "message": "Creating recipe...",
        "log_file": log_file
    }
    
    # Create git branch
    try:
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        branch_name = f"add-recipe-{package_name}-{timestamp}"
        
        # Create branch
        subprocess.run(
            ["git", "checkout", "-b", branch_name],
            cwd="spack-repo",
            capture_output=True,
            check=True
        )
        
        # Build the command
        command = f"Create a new recipe for {package_name} from {source_url}"
        if description:
            command += f". Additional context: {description}"
        
        # Run codex command
        success, output = run_codex_command(command, log_file)
        
        if success:
            task_status[task_id] = {
                "status": "completed",
                "message": f"Recipe created successfully for {package_name}",
                "log_file": log_file,
                "completed_at": datetime.now().isoformat()
            }
        else:
            task_status[task_id] = {
                "status": "failed",
                "message": f"Failed to create recipe for {package_name}",
                "log_file": log_file,
                "completed_at": datetime.now().isoformat()
            }
    
    except Exception as e:
        error_msg = f"Task failed: {str(e)}"
        with open(log_file, "w") as f:
            f.write(f"Error: {error_msg}\n")
        
        task_status[task_id] = {
            "status": "failed",
            "message": error_msg,
            "log_file": log_file,
            "completed_at": datetime.now().isoformat()
        }

async def debug_recipe_task(task_id: str, package_name: str):
    """Background task for debugging a recipe"""
    log_file = f"logs/debug-recipe-{task_id}.log"
    
    # Update task status
    task_status[task_id] = {
        "status": "running",
        "message": "Debugging recipe...",
        "log_file": log_file
    }
    
    try:
        timestamp = datetime.now().strftime("%Y%m%d%H%M%S")
        branch_name = f"debug-recipe-{package_name}-{timestamp}"
        
        # Create branch
        subprocess.run(
            ["git", "checkout", "main"],
            cwd="spack-repo",
            capture_output=True,
            check=True
        )
        subprocess.run(
            ["git", "pull"],
            cwd="spack-repo",
            capture_output=True,
            check=True
        )
        subprocess.run(
            ["git", "checkout", "-b", branch_name],
            cwd="spack-repo",
            capture_output=True,
            check=True
        )
        
        # Run codex command for debugging
        command = f"Try installing and validating {package_name} and debug the errors iteratively, until it succeeds."
        success, output = run_codex_command(command, log_file)
        
        if success:
            task_status[task_id] = {
                "status": "completed",
                "message": f"Recipe debugging completed for {package_name}",
                "log_file": log_file,
                "completed_at": datetime.now().isoformat()
            }
        else:
            task_status[task_id] = {
                "status": "failed",
                "message": f"Failed to debug recipe for {package_name}",
                "log_file": log_file,
                "completed_at": datetime.now().isoformat()
            }
    
    except Exception as e:
        error_msg = f"Task failed: {str(e)}"
        with open(log_file, "w") as f:
            f.write(f"Error: {error_msg}\n")
        
        task_status[task_id] = {
            "status": "failed",
            "message": error_msg,
            "log_file": log_file,
            "completed_at": datetime.now().isoformat()
        }

@app.post("/recipes/create", response_model=RecipeResponse)
async def create_recipe(request: RecipeRequest, background_tasks: BackgroundTasks):
    """Create a new Spack recipe using AI agent"""
    task_id = f"create-{request.package_name}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    
    # Add background task
    background_tasks.add_task(
        create_recipe_task,
        task_id,
        request.package_name,
        str(request.source_url),
        request.description
    )
    
    return RecipeResponse(
        task_id=task_id,
        status="started",
        message=f"Recipe creation started for {request.package_name}",
        log_file=f"logs/create-recipe-{task_id}.log"
    )

@app.post("/recipes/debug/{package_name}", response_model=RecipeResponse)
async def debug_recipe(package_name: str, background_tasks: BackgroundTasks):
    """Debug an existing Spack recipe using AI agent"""
    task_id = f"debug-{package_name}-{datetime.now().strftime('%Y%m%d%H%M%S')}"
    
    # Add background task
    background_tasks.add_task(debug_recipe_task, task_id, package_name)
    
    return RecipeResponse(
        task_id=task_id,
        status="started",
        message=f"Recipe debugging started for {package_name}",
        log_file=f"logs/debug-recipe-{task_id}.log"
    )

@app.get("/tasks/{task_id}", response_model=TaskStatus)
async def get_task_status(task_id: str):
    """Get the status of a task"""
    if task_id not in task_status:
        raise HTTPException(status_code=404, detail="Task not found")
    
    return TaskStatus(task_id=task_id, **task_status[task_id])

@app.get("/tasks/{task_id}/log")
async def get_task_log(task_id: str):
    """Get the log file for a task"""
    if task_id not in task_status:
        raise HTTPException(status_code=404, detail="Task not found")
    
    log_file = task_status[task_id].get("log_file")
    if not log_file or not os.path.exists(log_file):
        raise HTTPException(status_code=404, detail="Log file not found")
    
    with open(log_file, "r") as f:
        log_content = f.read()
    
    return JSONResponse(content={"task_id": task_id, "log": log_content})

@app.get("/health")
async def health_check():
    """Health check endpoint"""
    return {"status": "healthy", "timestamp": datetime.now().isoformat()}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000)
