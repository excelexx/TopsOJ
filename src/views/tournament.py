from flask import (Blueprint, flash, redirect, render_template, request, session,
                   current_app as app, url_for)
import logging
import os
import re
from werkzeug.security import generate_password_hash

from helpers import *  # noqa
from db import db

from flask import (Blueprint, flash, redirect, render_template, request, session, jsonify, 
                   current_app as app, url_for)
import logging
import os

api = Blueprint("tournament", __name__)

logger = logging.getLogger("TOPSOJ")

@api.route("/create")
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def tournament():
    tournaments_not_started=db.execute("""SELECT * FROM tournaments WHERE status=0""")
    tournaments_started=db.execute("SELECT * FROM tournaments WHERE status=1")
    tournaments_ended=db.execute("SELECT * FROM tournaments WHERE status=2")

    if len(tournaments_started)==1:
        #End Tournament
        pass
    else:
        if len(tournaments_not_started)==0:
            #Create Tournament
            return create_tournament()
        else:
            #Edit Tournament
            #when clicked into, display a page that shows different editing options
            #like rename, add team, add contest, start tournament and so on
            #for each editing option create a separate form /tournament/edit/option
            return edit_tournament(tournaments_not_started[0])

def create_tournament():
    db.execute("INSERT INTO tournaments (name, status) VALUES ('', 0)")
    flash("Tournament successfully created!", "success")
    return redirect("/admin/console")

def edit_tournament(tournament):
    print(tournament['name'])
    return render_template("/tournament/edit_tournament.html", tournament_name=tournament['name'])

@api.route("/edit/name", methods=["POST"])
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def change_name():
    tournaments_not_started=db.execute("""SELECT * FROM tournaments WHERE status=0""")
    tournaments_started=db.execute("SELECT * FROM tournaments WHERE status=1")
    tournaments_ended=db.execute("SELECT * FROM tournaments WHERE status=2")

    if len(tournaments_started)==1:
        flash("Tournament has started, cannot change name","danger")
        return jsonify({'error': 'back to admin console'}),400
    elif len(tournaments_not_started)==0:
        flash("No tournament to be changed","danger")
        return jsonify({'error': 'back to admin console'}),400

    tournament=tournaments_not_started[0]

    NewName=request.get_json()['name']
    if not NewName:
        flash("No name specified, please try again","danger")
        return jsonify({'status': 'success'}),200

    db.execute("UPDATE tournaments SET name=? WHERE id=?", NewName, tournament['id'])

    flash('Tournament name changed','success')
    return jsonify({'status': 'success'}),200

@api.route("/edit/add_team", methods=["POST"])
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def add_team():
    tournaments_not_started=db.execute("""SELECT * FROM tournaments WHERE status=0""")
    tournaments_started=db.execute("SELECT * FROM tournaments WHERE status=1")
    tournaments_ended=db.execute("SELECT * FROM tournaments WHERE status=2")

    if len(tournaments_started)==1:
        flash("Tournament has started, cannot add team","danger")
        return jsonify({'error': 'back to admin console'}),400
    elif len(tournaments_not_started)==0:
        flash("No tournament to be changed","danger")
        return jsonify({'error': 'back to admin console'}),400

    tournament=tournaments_not_started[0]

    NewTeam=request.get_json()['teamid']
    if not NewTeam:
        flash("No team specified, please try again","danger")
        return jsonify({'status': 'success'}),200
    try:
        NewTeam=int(NewTeam)
    except:
        flash("Bad team id. Should be an integer","danger")
        return jsonify({'status': 'success'}),200

    team=db.execute("SELECT * FROM users WHERE id=:id AND team_account=1",id=NewTeam)
    if len(team)!=1:
        flash("Id provided is not a team account. Please try again","danger")
        return jsonify({'status': 'success'}),200

    cache=db.execute("SELECT * FROM tournament_teams WHERE team_user_id=:tid AND tournament_id=:toid",tid=NewTeam,toid=tournament['id'])
    if len(cache)!=0:
        flash("Team already exists in tournament","danger")
        return jsonify({'status': 'success'}),200
    
    db.execute("INSERT INTO tournament_teams (team_user_id,tournament_id) VALUES (:tid,:toid)", tid=NewTeam, toid=tournament['id'])

    flash(f'Team {team[0]["username"]} Added','success')
    return jsonify({'status': 'success'}),200

    
