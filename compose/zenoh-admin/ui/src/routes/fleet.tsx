import { createFileRoute, redirect } from '@tanstack/react-router'

// The old address of the Fleet page, kept for bookmarks and for links in alerts.
export const Route = createFileRoute('/fleet')({
  beforeLoad: () => { throw redirect({ to: '/edge-routers' }) },
})
