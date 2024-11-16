from flask import (Blueprint, flash, redirect, render_template, request, session,
                   current_app as app, url_for)
import logging
import os
import re
from werkzeug.security import generate_password_hash

from helpers import *  # noqa
from db import db

api = Blueprint("tournament", __name__)

logger = logging.getLogger("TOPSOJ")

@api.route("/create")
@perm_required(["ADMIN","SUPERADMIN","CONTENT_MANAGER"])
def tournament():
    print(1)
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
            pass

def create_tournament():
    db.execute("INSERT INTO tournaments (name, status) VALUES ('', 0)")
    flash("Tournament successfully created!", "success")
    return redirect("/admin/console")
    
    
