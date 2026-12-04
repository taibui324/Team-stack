# Review threads

Fetch every review thread on the PR. Follow `pageInfo.endCursor` until
`hasNextPage` is false:

```bash
gh api graphql --paginate -F owner=OWNER -F repo=REPO -F pr=123 -f query='
query($owner: String!, $repo: String!, $pr: Int!, $endCursor: String) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $pr) {
      reviewThreads(first: 100, after: $endCursor) {
        pageInfo { hasNextPage endCursor }
        nodes {
          id
          isResolved
          isOutdated
          comments(first: 20) {
            nodes { body path line author { login } createdAt url }
          }
        }
      }
    }
  }
}'
```

Keep threads where `isResolved` is false and the first comment comes from the
Code Review bot. Its severity marker (🔴 Important, 🟡 Nit, 🟣 Pre-existing)
is at the start of that comment. An outdated thread still counts until it is
resolved.

Reply to a thread to explain a false positive:

```bash
gh api graphql -f threadId=THREAD_ID -f body='Not a bug: ...' -f query='
mutation($threadId: ID!, $body: String!) {
  addPullRequestReviewThreadReply(input: {pullRequestReviewThreadId: $threadId, body: $body}) {
    comment { url }
  }
}'
```

Code Review resolves its own threads when a later review finds the issue
fixed or the reply convincing. Leave its threads for it to resolve; a
[Claude Approvals](https://code.claude.com/docs/en/code-review-pull-requests)
check may not count a thread that a person or agent resolved by hand.
