from flask import (Blueprint, flash, redirect, render_template, request, session,
                   current_app as app, url_for)
import logging
import os

from helpers import *  # noqa
from db import db

api = Blueprint("organization", __name__)

logger = logging.getLogger("TOPSOJ")

@api.route("/<org_id>")
def organization(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404
    
    data = db.execute("SELECT * FROM organizations WHERE id=:oid", oid = org_id)
    owner = db.execute("SELECT username FROM users WHERE id=:oid", oid = data[0]["owner_id"])[0]["username"]
    member_count = db.execute("SELECT COUNT(DISTINCT user_id) AS cnt FROM organization_members WHERE org_id=:oid", oid = org_id)[0]["cnt"]
    inside_organization = False
    owned = False
    if session.get("user_id"):
        user_org_data = db.execute("SELECT * FROM organization_members WHERE org_id=:oid AND user_id=:uid", oid = org_id, uid = session["user_id"])
        if user_org_data:
            inside_organization = True
            if user_org_data[0]["admin"] == 1:
                owned = True
    pending_request = False
    if session.get("user_id"):
        pending_request = len(db.execute("SELECT * FROM organization_join_requests WHERE org_id=? AND user_id=? AND accepted=0", org_id, session["user_id"])) > 0
    return render_template("organization/organization.html", data=data[0], owner=owner, member_count=member_count,inside_organization=inside_organization, owned=owned, pending_request=pending_request)

@api.route("/<org_id>/members")
def org_members(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404

    org_data = db.execute("SELECT * FROM organizations WHERE id=:oid", oid = org_id)
    user_data = db.execute("SELECT users.* FROM users INNER JOIN organization_members ON users.id=organization_members.user_id WHERE organization_members.org_id=? ORDER BY total_points DESC", org_id)
    is_owner = session["user_id"] == db.execute("SELECT owner_id FROM organizations WHERE id=:oid", oid=org_id)[0]["owner_id"] if session.get("user_id") else False
    return render_template("organization/members.html", org_data=org_data[0], user_data=user_data, is_owner=is_owner)

@api.route("/<org_id>/members/remove", methods=["POST"])
@login_required
def remove_user(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404

    if not has_org_perms(org_id):
        return redirect("/")

    org_data = db.execute("SELECT name, id FROM organizations WHERE id=:oid", oid = org_id)
    user_id = request.form.get("user_id")
    if not user_id:
        flash("No user ID specified, please try again.", "danger")
        return redirect("/organization/" + org_id + "/members")
        
    if not db.execute("SELECT * FROM organization_members WHERE org_id=? AND user_id=?", org_id, user_id):
        flash("User is not in this organization.", "danger")
        return redirect("/organization/" + org_id + "/members")
    if int(user_id) == session["user_id"]:
        flash("You can not remove yourself from an organization.", "danger")
        return redirect("/organization/" + org_id + "/members")

    db.execute("DELETE FROM organization_members WHERE org_id=? AND user_id=?", org_id, user_id)
    db.execute("DELETE FROM organization_join_requests WHERE org_id=? AND user_id=?", org_id, user_id)

    flash("User and their join requests (if any) successfully removed from organization.", "success")
    logger.info((f"User #{user_id} removed from organization {org_data[0]['name']} ({org_data[0]['id']}) by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "contest"})
    return redirect("/organization/" + org_id + "/members")

@api.route("/<org_id>/members/transfer", methods=["POST"])
@login_required
def transfer_ownership(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404

    if not has_org_perms(org_id):
        return redirect("/")

    new_owner_id = request.form.get("user_id")
    if not new_owner_id:
        flash("No user ID specified, please try again.", "danger")
        return redirect("/organization/" + org_id + "/members")
    
    if not db.execute("SELECT * FROM organization_members WHERE org_id=? AND user_id=?", org_id, new_owner_id):
        flash("User is not in this organization.", "danger")
        return redirect("/organization/" + org_id + "/members")

    org_data = db.execute("SELECT name, id FROM organizations WHERE id=:oid", oid = org_id)
    
    current_owner_id = db.execute("SELECT owner_id FROM organizations WHERE id=:oid", oid=org_id)[0]["owner_id"]
    if new_owner_id == current_owner_id:
        flash("The user you are trying to transfer ownership to is already the owner.", "danger")
        return redirect("/organization/" + org_id + "/members")

    new_owner_username = db.execute("SELECT username FROM users WHERE id=:uid", uid=new_owner_id)[0]['username']
    current_owner_username = db.execute("SELECT username FROM users WHERE id=:uid", uid=current_owner_id)[0]['username']

    db.execute("UPDATE organizations SET owner_id=? WHERE id=?", new_owner_id, org_id)
    db.execute("UPDATE organization_members SET admin=1 WHERE org_id=? AND user_id=?", org_id, new_owner_id)
    db.execute("UPDATE organization_members SET admin=0 WHERE org_id=? AND user_id=?", org_id, current_owner_id)

    flash(f"Organization ownership successfully transferred to {new_owner_username} ({new_owner_id}).", "success")
    logger.info((f"Ownership of organization {org_data[0]['name']} ({org_data[0]['id']}) transferred from user #{current_owner_id} ({current_owner_username}) to user #{new_owner_id} ({new_owner_username}) by "
                 f"user #{session['user_id']} ({session['username']})"),
                extra={"section": "contest"})
    return redirect("/organization/" + org_id + "/members")

@api.route("/<org_id>/dashboard")
@login_required
def org_dashboard(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404

    if not has_org_perms(org_id):
        return redirect("/")

    data = db.execute("SELECT * FROM organizations WHERE id=?", org_id)
    return render_template("organization/dashboard.html", data=data[0])


@api.route("/<org_id>/join")
@login_required
def join_org(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404
    org_data = db.execute("SELECT private, name FROM organizations WHERE id=:oid", oid = org_id)
    if org_data[0]['private'] and not check_perm(["ADMIN", "SUPERADMIN"]):
        flash("You can not join a private organization unless you request to join.", "danger")
        return redirect("/organization/" + org_id)
    db.execute("INSERT INTO organization_members (org_id, user_id) VALUES (?, ?)", org_id, session["user_id"])
    flash(f'You have joined the organization \"{org_data[0]['name']}\".', 'success')
    logger.info((f"User #{session['user_id']} ({session['username']}) joined "
                 f"organization {org_id}"), extra={"section": "organization"})
    return redirect("/organization/" + org_id)

@api.route("/<org_id>/request", methods=["GET", "POST"])
@login_required
def request_join(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404
    org_data = db.execute("SELECT * FROM organizations WHERE id=:oid", oid = org_id)
    if not org_data[0]['private']:
        return redirect("/organization/" + org_id + "/join")
    if check_perm(["ADMIN", "SUPERADMIN"]):
        db.execute("INSERT INTO organization_members (org_id, user_id, admin) VALUES (?, ?, 1)", org_id, session["user_id"])
        flash(f'You have been automatically added to the organization \"{org_data[0]['name']}\" as an admin.', 'success')
        logger.info((f"User #{session['user_id']} ({session['username']}) joined "
                     f"organization {org_id} as an admin"), extra={"section": "organization"})
        return redirect("/organization/" + org_id)
    if request.method == "GET":
        return render_template("organization/requestjoin.html", org_data=org_data[0])
    if db.execute("SELECT * FROM organization_join_requests WHERE org_id=? AND user_id=? AND accepted=0", org_id, session["user_id"]):
        flash("You already have a pending request to join this organization.", "danger")
        return render_template("organization/requestjoin.html", org_data=org_data[0]), 400
    request_message = request.form.get("request-message")
    if len(request_message) > 1000:
        flash("Request message exceeds 1000 character limit.", "danger")
        return render_template("organization/requestjoin.html", org_data=org_data[0]), 400
    if not request_message:
        flash("Request message cannot be empty.", "danger")
        return render_template("organization/requestjoin.html", org_data=org_data[0]), 400
    db.execute("INSERT INTO organization_join_requests (org_id, user_id, message) VALUES (?, ?, ?)", org_id, session["user_id"], request_message)
    flash(f'Your request to join the organization \"{org_data[0]['name']}\" has been sent.', 'success')
    logger.info((f"User #{session['user_id']} ({session['username']}) requested to join "
                    f"organization {org_id}"), extra={"section": "organization"})
    return redirect("/organization/" + org_id)

@api.route("/<org_id>/requests")
@login_required
def view_org_requests(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404

    if not has_org_perms(org_id):
        return redirect("/")

    org_data = db.execute("SELECT * FROM organizations WHERE id=:oid", oid = org_id)
    if len(org_data) == 0:
        return render_template("organization/org_noexist.html"), 404
    
    name = db.execute("SELECT name FROM organizations WHERE id=:oid", oid=org_id)[0]["name"]
    join_requests = db.execute("SELECT organization_join_requests.*, users.username FROM organization_join_requests JOIN users ON organization_join_requests.user_id = users.id WHERE org_id=? ORDER BY date_sent DESC", org_id)
    
    return render_template("organization/viewrequests.html", name=name, org_id=org_id, join_requests=join_requests)

@api.route("/<org_id>/acceptrequest/<req_id>")
@login_required
def acceptrequest(org_id, req_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404

    if not has_org_perms(org_id):
        return redirect("/")

    org_name = db.execute("SELECT name FROM organizations WHERE id=:oid", oid = org_id)[0]['name']
    req_data = db.execute("SELECT * FROM organization_join_requests WHERE id=:rid", rid = req_id)
    if len(req_data) == 0:
        flash("That request does not exist.", "danger")
        return redirect("/organization/" + org_id + "/requests")
    
    db.execute("INSERT INTO organization_members (org_id, user_id) VALUES (?, ?)", org_id, req_data[0]["user_id"])
    db.execute("UPDATE organization_join_requests SET accepted=1 WHERE id=:rid", rid = req_id)
    
    flash(f'Successfully accepted the request to join the organization \"{org_name}\"', 'success')
    return redirect("/organization/" + org_id + "/members")

@api.route("/<org_id>/leave")
@login_required
def leave_org(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404
    org_name = db.execute("SELECT name FROM organizations WHERE id=:oid", oid = org_id)[0]['name']
    is_owner = session["user_id"] == db.execute("SELECT owner_id FROM organizations WHERE id=:oid", oid=org_id)[0]["owner_id"]
    in_org = db.execute("SELECT * FROM organization_members WHERE org_id=:oid AND user_id=:uid", oid = org_id, uid = session["user_id"])
    if not in_org:
        flash("You are not in this organization.", "danger")
        return redirect("/organization/" + org_id)
    if is_owner:
        flash("You can not leave an organization you own. Ask an admin to transfer ownership or delete this organization.", "danger")
        return redirect("/organization/" + org_id)
    db.execute("DELETE FROM organization_members WHERE org_id=? AND user_id=?", org_id, session["user_id"])
    flash(f'You have left the organization \"{org_name}\".', 'success')
    logger.info((f"User #{session['user_id']} ({session['username']}) left "
                 f"organization {org_id}"), extra={"section": "organization"})
    return redirect("/organization/" + org_id)

@api.route("/<org_id>/edit", methods=["GET", "POST"])
@login_required
def editorganization(org_id):
    if not org_exists(org_id):
        flash('That organization does not exist', 'danger')
        return redirect("/organization/organizations")

    if not has_org_perms(org_id):
        return redirect("/")

    data = db.execute("SELECT * FROM organizations WHERE id=:oid", oid=org_id)
    is_owner = session["user_id"] == data[0]["owner_id"] if session.get("user_id") else False

    if request.method == "GET":
        return render_template("organization/editorganization.html", data=data[0], is_owner=is_owner)
    
    new_name = data[0]["name"] if is_owner and not check_perm(["ADMIN", "SUPERADMIN"]) else request.form.get("name")
    new_description_md = request.form.get("description_md").replace('\r', '')
    new_description_html = request.form.get("description_html").replace('\r', '')

    if not new_name:
        flash('Name cannot be empty', 'danger')
        return render_template("organization/editorganization.html", data=data[0], is_owner=is_owner), 400
    if not new_description_md:
        flash('Description cannot be empty', 'danger')
        return render_template("organization/editorganization.html", data=data[0], is_owner=is_owner), 400
    
    db.execute("UPDATE problems SET category=:new_name WHERE category=:old_name", new_name=new_name, old_name=data[0]["name"])
    db.execute("UPDATE organizations SET name=:name WHERE id=:oid", name=new_name, oid=org_id)
    
    write_file('metadata/organizations/' + org_id + '.md', new_description_md)
    write_file('metadata/organizations/' + org_id + '.html', new_description_html)
    
    logger.info((f"User #{session['user_id']} ({session['username']}) updated "
                 f"organization {org_id}"), extra={"section": "organization"})
    flash('Organization successfully edited', 'success')
    return redirect("/organization/" + org_id)

@api.route("/<org_id>/createproblem", methods=["GET", "POST"])
@login_required
def createproblem(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404

    if not has_org_perms(org_id):
        return redirect("/")

    org_data = db.execute("SELECT * FROM organizations WHERE id=:oid", oid = org_id)
    if request.method == "GET":
        return render_template("organization/createproblem.html", org_data=org_data[0])
    
    problem_id = request.form.get("id")
    name = request.form.get("name")
    category = org_data['name']
    description_md = request.form.get("description_md").replace('\r', '')
    description_html = request.form.get("description_html").replace('\r', '')
    hints_md = request.form.get("hints_md").replace('\r', '')
    hints_html = request.form.get("hints_html").replace('\r', '')
    point_value = request.form.get("point_value")
    ans = request.form.get("answer")
    taglist = request.form.getlist("taglist[]")
    taglist = json.loads(taglist[0]) if taglist else []

    if (not problem_id or not name or not description_md or not point_value
            or not category or not ans):
        flash('You have not entered all required fields', 'danger')
        return render_template("problem/create.html"), 400

    # Check if problem ID is valid
    if not verify_text(problem_id):
        flash('Invalid problem ID', 'danger')
        return render_template("problem/create.html"), 400

    # Check if flag is valid
    if not verify_flag(ans):
        flash('Invalid flag', 'danger')
        return render_template("problem/create.html"), 400

    description_md = description_md.replace('\r', '')
    if not hints_md:
        hints_md = ""

    problem_info = db.execute("SELECT id FROM problems WHERE id=:problem_id OR name=:name",
                              problem_id=problem_id, name=name)
    if len(problem_info) != 0:
        flash('A problem with this name or ID already exists', 'danger')
        return render_template("organization/createproblem.html"), 400

    db.execute(("INSERT INTO problems (id, name, point_value, category, flag, draft, "
                "flag_hint, instanced, private, private_org) VALUES (:id, :name, :point_value, :category, "
                ":flag, :draft, :fhint, :inst)"),
               id=problem_id, name=name, point_value=point_value, category=category,
               flag=ans, draft=False, fhint="", inst=False, private=True, private_org=org_id)

    # Add to tags table
    tags_raw = db.execute("SELECT name FROM tags")
    curr_tags = [] if not tags_raw else set([val['name'] for val in tags_raw])
    for tag in taglist:
        if tag not in curr_tags:
            db.execute("INSERT INTO tags (name) VALUES (:name)", name=tag)
        tid = db.execute("SELECT id FROM tags WHERE name=:name", name=tag)[0]['id']
        db.execute(("INSERT INTO problem_tags (tag_id, problem_id) "
                    "VALUES (:tid, :pid)"), tid=tid, pid=problem_id)

    os.makedirs('metadata/problems/' + problem_id)
    write_file('metadata/problems/' + problem_id + '/description.md', description_md)
    write_file('metadata/problems/' + problem_id + '/description.html', description_html)
    write_file('metadata/problems/' + problem_id + '/hints.md', hints_md)
    write_file('metadata/problems/' + problem_id + '/hints.html', hints_html)
    open('metadata/problems/' + problem_id + '/editorial.md', 'w').close()

    flash('Problem successfully created', 'success')
    logger.info((f"User #{session['user_id']} ({session['username']}) created "
                 f"a private problem (id: {problem_id}, title: {name}) problem in organization {org_data['name']} ({org_id})"), extra={"section": "organization"})
    return redirect("/problem/" + problem_id)

@api.route("/<org_id>/delete", methods=["GET", "POST"])
@admin_required
def delete_org(org_id):
    if not org_exists(org_id):
        return render_template("organization/org_noexist.html"), 404
    name = db.execute("SELECT name FROM organizations WHERE id=:oid", oid=org_id)[0]['name']
        
    if request.method == "GET":
        return render_template("organization/delete_confirm.html", data=name)

    if not has_org_perms(org_id):
        return redirect("/")
    
    db.execute("BEGIN")
    db.execute("DELETE FROM organizations WHERE id=:oid", oid=org_id)
    db.execute("DELETE FROM organization_members WHERE org_id=:oid", oid=org_id)
    db.execute("DELETE FROM organization_join_requests WHERE org_id=:oid", oid=org_id)
    db.execute("UPDATE problems SET private=0 WHERE private_org=:oid AND private=1", oid=org_id)
    db.execute("UPDATE problems SET private_org=0 WHERE private_org=:oid", oid=org_id)
    db.execute("COMMIT")
    
    os.remove('metadata/organizations/' + org_id + '.md')
    os.remove('metadata/organizations/' + org_id + '.html')
    
    logger.info((f"User #{session['user_id']} ({session['username']}) deleted "
                 f"organization {org_id}"), extra={"section": "organization"})
    flash('Organization successfully deleted', 'success')
    return redirect("/organizations")