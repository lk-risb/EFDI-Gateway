import { createFileRoute, redirect } from '@tanstack/react-router'

// The old Network page is part of the Topology page now; the address is kept for bookmarks.
export const Route = createFileRoute('/network')({
  beforeLoad: () => { throw redirect({ to: '/topology' }) },
})
