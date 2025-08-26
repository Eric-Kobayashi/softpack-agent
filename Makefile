NODE?=node
NPM?=npm
PYTHON?=.venv/bin/python
UVICORN?=$(PYTHON) -m uvicorn
COMPOSE?=docker compose

.PHONY: start stop frontend backend serve stop-serve

start:
	@echo "Starting backend (8002) and frontend (5173)..."
	@nohup $(UVICORN) backend.main:app --host 0.0.0.0 --port 8002 --log-level info >/tmp/softpack-agent-uvicorn-8002.log 2>&1 &
	@cd frontend && nohup $(NODE) server.js >/tmp/softpack-agent-frontend.log 2>&1 &
	@echo "Backend: http://127.0.0.1:8002"
	@echo "Frontend: http://127.0.0.1:5173"

stop:
	@pkill -f "uvicorn backend.main:app" || true
	@pkill -f "node server.js" || true
	@echo "Stopped backend and frontend."

backend:
	@nohup $(UVICORN) backend.main:app --host 0.0.0.0 --port 8002 --log-level info >/tmp/softpack-agent-uvicorn-8002.log 2>&1 &
	@echo "Backend started at http://127.0.0.1:8002"

frontend:
	@cd frontend && nohup $(NODE) server.js >/tmp/softpack-agent-frontend.log 2>&1 &
	@echo "Frontend started at http://127.0.0.1:5173"

serve:
	@echo "Starting backend (8002) and dockerized nginx+frontend (80->nginx, frontend:3001)..."
	@nohup $(UVICORN) backend.main:app --host 0.0.0.0 --port 8002 --log-level info >/tmp/softpack-agent-uvicorn-8002.log 2>&1 &
	@$(COMPOSE) up -d --build
	@echo "Proxy: http://127.0.0.1/ (frontend via nginx)"
	@echo "API via proxy: http://127.0.0.1/api"

stop-serve:
	@$(COMPOSE) down || true
	@pkill -f "uvicorn backend.main:app" || true
	@echo "Stopped dockerized nginx+frontend and backend."
