# AI Tools Disclosure


## In the product

No AI model runs in FogRights. The rules engine (`src/engine/rules.py`) is deterministic Python, and no LLM or Amazon Bedrock call is made anywhere in the backend. The same input always produces the same output.

## In building the project

- **Application code (rules engine, router, upload handler, SAM template):** 
Assisted by Claude sonnet 5.5 and Gemini helium for drafting, the code, infrastructure config, and tests.

- **Frontend & demo assets:**
Assisted by Claude and Gemini for layout styling and the interactive demo presentation deck.

- **Verification:** 
All logic, deployments, tests, and rule citations were human reviewed, tested, and verified.

## Sample data

The documents used in the demo for flight 6E-2041 were generated for the demo. They are labeled "Sample document" and are not real airline records. The passenger and booking reference in them are invented.
