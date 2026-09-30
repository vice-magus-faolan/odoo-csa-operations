"""Use the installed Odoo 19 loader, not AST guesses, to enumerate tests."""
import json
import os

from odoo.tests import loader
from odoo.tests.tag_selector import TagsSelector
from odoo.tools import config

modules = os.environ["CSA_DISCOVERY_MODULES"].split(",")
config["test_tags"] = os.environ["CSA_DISCOVERY_TAGS"]
imported = []
selected = {"at_install": [], "post_install": []}
config_tags = TagsSelector(config["test_tags"])
for module in modules:
    for test_module in loader.get_test_modules(module):
        for case in loader.get_module_test_cases(test_module):
            imported.append(case.id())
            for phase in selected:
                if TagsSelector(phase).check(case) and config_tags.check(case):
                    selected[phase].append(case.id())
print("CSA_DISCOVERY_JSON=" + json.dumps({"imported": imported, "selected": selected}, sort_keys=True))
