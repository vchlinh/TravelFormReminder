Final Project Proposal: AIT Travel Form Assistant
Project Proposal: AIT requires students to complete a travel form whenever they travel outside Hungary but I often forget to do it. I plan to build a personal AI-powered assistant that gathers travel information from my booking confirmation emails, prepares answers for the travel form, and reminds me to complete it every Thursday.
The application will have three primary features:

1. Travel Detection: Identify upcoming trips by searching my Gmail for booking confirmations.
2. Travel Form Preparation: Extract and combine travel information from multiple emails into editable answers in the format of AIT’s travel form. Provide links to the original emails and highlight missing or conflicting information.
3. Automated Reminders: Check for upcoming trips every Thursday, remind me to complete the travel form, and send follow-up reminders until I confirm submission.
   Technical Details:

- Application architecture: Python and Streamlit for an interactive UI.
- Local LLM inference: Ollama with Gemma 3:4B.
- Gmail integration and MCP: Build a read-only MCP server using the Gmail API, OAuth 2.0, and the Python MCP SDK, with tools for searching and reading emails.
- Structured outputs: Pydantic schemas for validating travel information.
- Data storage: SQLite for storing trips and tracking form submission status.
- Task scheduling: APScheduler for weekly Gmail scans and follow-up reminders.
- AI reliability and security: Verify extracted information against original emails, flag missing or conflicting details, handle booking cancellations, and protect against prompt injection. Use read-only Gmail permissions and process email content locally.
  Evaluation and Quality Assurance:
- Create a golden dataset of approximately 10-20 test cases using past personal booking emails and artificial examples.
- Develop an evaluation script to measure travel detection accuracy, information extraction accuracy, booking grouping accuracy, incorrect reminders, and prompt injection resistance.
  Stretch Goals (need to research more):
- Google Forms integration: Generate prefilled travel form links for review and submission.
- Background notifications: Run scheduled Gmail scans and deliver desktop notifications even when the Streamlit interface is closed.
  Side note: Google has recently released its official Gmail MCP server. I would also like to test it after building my own MCP server to see the difference.

Professor's Feedback:
Hello, I've checked your project proposal.
It is a great idea that solves a practical problem, and you have already thought carefully about reliability and evaluation!

Given the limited time left in the semester, I would focus first on reading booking emails and preparing editable travel form answers or something similar thaas simple enough...
A manual “check for trips” button is perfectly fine for the initial version, and later you can add scheduled reminders and prefilled forms, don't worry!

For implementation, I recommend considering:

Start with saved example emails to get extraction working before connecting Gmail.
Connect Gmail using the read-only scope, and keep the original email ID alongside each extracted detail so users can check its source: https://developers.google.com/workspace/gmail/api/auth/scopes.
Google's official Gmail MCP server could be a useful comparison, but building your own and comparing both can remain optional: https://developers.google.com/workspace/gmail/api/reference/mcp. I think the Gmail integration is already an extra feature, so don't worry if you can not fully finish it.
So it is totally fine if the final version has a smaller feature set.

Let me know if you need any help!
