import os

from dotenv import load_dotenv

load_dotenv()

from flask import Flask

from app.config import DevelopmentConfig, ProductionConfig
from app.extensions import csrf, db, login_manager, migrate


def create_app(config_object=None):
	app = Flask(__name__, instance_relative_config=True)
	selected_config = config_object or (
		ProductionConfig if os.getenv("FLASK_ENV") == "production" else DevelopmentConfig
	)
	if isinstance(selected_config, dict):
		app.config.from_object(DevelopmentConfig)
		app.config.update(selected_config)
	else:
		app.config.from_object(selected_config)
	os.makedirs(app.instance_path, exist_ok=True)
	os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)
	os.makedirs(app.config["VECTOR_STORE_FOLDER"], exist_ok=True)

	db.init_app(app)
	migrate.init_app(app, db)
	login_manager.init_app(app)
	csrf.init_app(app)
	login_manager.login_view = "auth.login"
	login_manager.login_message_category = "warning"

	from app import models  # noqa: F401
	from app.routes.auth import auth_bp
	from app.routes.chat import chat_bp
	from app.routes.dashboard import dashboard_bp
	from app.routes.documents import documents_bp
	from app.routes.knowledge_spaces import spaces_bp
	from app.routes.main import main_bp
	from app.routes.settings import settings_bp

	for blueprint in (main_bp, auth_bp, dashboard_bp, documents_bp, spaces_bp, chat_bp, settings_bp):
		app.register_blueprint(blueprint)

	@app.errorhandler(413)
	def request_entity_too_large(_error):
		from flask import flash, redirect, request, url_for

		limit_mb = app.config["MAX_CONTENT_LENGTH"] // (1024 * 1024)
		flash(f"The upload request exceeds the {limit_mb} MB total limit.", "danger")
		return redirect(request.referrer or url_for("main.index"))

	return app
