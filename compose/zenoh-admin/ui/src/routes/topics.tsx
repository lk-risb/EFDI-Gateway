import { createFileRoute, redirect } from '@tanstack/react-router'

// The topic catalog is a tab of the Live traffic page now; the old address is kept for bookmarks.
export const Route = createFileRoute('/topics')({
  beforeLoad: () => { throw redirect({ to: '/flow', search: { tab: 'topics' } }) },
})
