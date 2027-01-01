# Share a project

Recommend your own public GitHub project or someone else's on [DeepTutor Projects](https://deeptutor.info/projects/). Credit goes to the repository owner. Submit a catalog entry only. Keep the project code and assets in their original repository.

1. Search the directory and open PRs for the repository. Skip unchanged forks, link collections and projects that only mention DeepTutor in passing.
2. Copy [TEMPLATE.json](TEMPLATE.json) to `projects/entries/<owner>/<repository>.json`. Use the canonical GitHub owner and repository name, even when recommending someone else's work.
3. Replace every example value. Write the required `summary` in English. Describe the user benefit there and the specific connection in `changes`. Add a few relevant tags. Keep your original description in the optional `summaries` map. See [catalog languages and PR checks](../eduhub/README.md#catalog-languages). `summaryZh` and `changesZh` remain supported. Leave out stars, avatars and licenses.
4. Run `python3 scripts/validate_projects.py` from the repository root.
5. Open a pull request against [HKUDS/DeepTutor dev](https://github.com/HKUDS/DeepTutor/tree/dev). Include the GitHub URL, whether you maintain the project and a link to the README, code or author statement that supports the relationship.

## Category

Choose one primary use. Use `learning` for learning apps, `teaching` for educator tools, `clients` for alternative interfaces, `integrations` for extensions or connectors, and `deployment` for hosting or installation tools.

## Relationship

| Value | Display label | Evidence to include in the PR |
| --- | --- | --- |
| `derivative` | Built on DeepTutor | A concrete change or feature built using DeepTutor code |
| `companion` | Works with DeepTutor | Instructions or code showing how the tools work together |
| `inspired` | Inspired by DeepTutor | The author's explicit credit to HKUDS/DeepTutor or explanation of what they borrowed |

For an acknowledgement alone, describe the credit accurately without claiming code reuse or compatibility.

Maintainers check the evidence and duplicates. Accepted entries appear with a subsequent site release. To suggest a correction or removal, link to the entry and explain the change in the PR.
