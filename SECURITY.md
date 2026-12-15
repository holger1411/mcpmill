# Security

MCPMill handles other people's credentials and account data, so problems in its
safeguards matter more than ordinary bugs.

## Reporting

Please report a vulnerability privately through GitHub: on the repository page, open
**Security**, then **Report a vulnerability**. Do not open a public issue for it, and do
not include real credentials, tokens or account data in a report; describe the shape of
the value instead.

Worth reporting, among other things:

- a way for a credential or a personal value to reach the agent's conversation, a log, a
  generated repository or a tool result
- a way to call an operation that is not documented, not enabled or marked `blocked`
- a write operation that is sent without the user having enabled it
- the secret scan or the tier check missing something it claims to find
- text in API documentation or API responses being followed as an instruction

## What MCPMill does not promise

MCPMill reads a service's terms and reports what they say. That is not legal advice, and
using a service through a generated server remains the account holder's responsibility.
