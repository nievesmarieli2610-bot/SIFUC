from flask import Blueprint, jsonify, request, session

from app.services.administration import (
    delete_admin_user,
    list_audit_events,
    list_users,
    save_admin_user,
    update_company,
    get_company,
)
from app.services.security import root_required

administration = Blueprint("administration", __name__, url_prefix="/api")


@administration.get("/usuarios")
@root_required
def get_users():
    return jsonify(users=list_users())


@administration.post("/usuarios")
@root_required
def post_user():
    user_id = save_admin_user(request.get_json(silent=True), session["user_id"])
    return jsonify(id=user_id), 201


@administration.put("/usuarios/<int:user_id>")
@root_required
def put_user(user_id):
    save_admin_user(request.get_json(silent=True), session["user_id"], user_id=user_id)
    return "", 204


@administration.delete("/usuarios/<int:user_id>")
@root_required
def delete_user(user_id):
    delete_admin_user(user_id, session["user_id"])
    return "", 204


@administration.get("/empresa")
@root_required
def get_company_data():
    return jsonify(company=get_company())


@administration.put("/empresa")
@root_required
def put_company_data():
    return jsonify(company=update_company(request.get_json(silent=True), session["user_id"]))


@administration.get("/auditoria")
@root_required
def get_audit_data():
    return jsonify(events=list_audit_events(
        module=request.args.get("module") or None,
        search=request.args.get("search") or None,
    ))
