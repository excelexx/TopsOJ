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

    print(tournaments_not_started[0])
    tournament=tournaments_not_started[0]

    NewName=request.get_json()['name']
    print(NewName)
    if not NewName:
        flash("No name specified, please try again","danger")
        return jsonify({'status': 'success'}),200

    print(type(tournament['id']))
    db.execute("UPDATE tournaments SET name=? WHERE id=?", NewName, tournament['id'])

    print("success")
    flash('Tournament name changed','success')
    return jsonify({'status': 'success'}),200

    
