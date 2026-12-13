"""Print the OpenAPI schema. Used to generate the TypeScript client."""

import json
import sys

from supportapp.main import app

if __name__ == "__main__":
    json.dump(app.openapi(), sys.stdout, indent=2, sort_keys=True)
    sys.stdout.write("\n")
