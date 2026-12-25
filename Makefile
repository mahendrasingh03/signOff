.PHONY: up down logs test lock
up:        ## Build and start everything at http://localhost:3000
	docker compose up --build -d
down:
	docker compose down
logs:
	docker compose logs -f api worker
test:      ## Backend tests in containers, against a throwaway database
	docker compose up -d --wait postgres redis
	-docker compose exec -T postgres createdb -U signoff signoff_test
	docker compose run --rm --no-deps -u root -v ./backend:/srv \
	  -e DATABASE_URL=postgresql+psycopg://signoff:$${POSTGRES_PASSWORD:-signoff}@postgres:5432/signoff_test \
	  -e REDIS_URL=redis://redis:6379/9 api \
	  sh -c "pip install -q pytest && alembic upgrade head && python -m app.setup_checkpoints && python -m pytest -q"
lock:      ## Freeze every transitive version into the requirements
	docker compose run --rm --no-deps -T api pip freeze > backend/requirements.lock
