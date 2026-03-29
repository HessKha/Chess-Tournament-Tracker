# wsgi.py — Point d'entrée WSGI pour PythonAnywhere
#
# Sur PythonAnywhere, modifier le fichier WSGI fourni (onglet Web > WSGI config)
# pour y mettre le contenu suivant en adaptant USERNAME et PROJECTNAME :
#
#   import sys
#   path = '/home/USERNAME/PROJECTNAME'
#   if path not in sys.path:
#       sys.path.insert(0, path)
#   from wsgi import application
#
# Ce fichier expose l'objet Flask sous le nom `application` attendu par les
# serveurs WSGI (gunicorn, uWSGI, mod_wsgi…).

import sys
import os

# Garantit que les imports relatifs (scraper.py) fonctionnent quel que soit le CWD
sys.path.insert(0, os.path.dirname(__file__))

from app import app as application  # noqa: F401
