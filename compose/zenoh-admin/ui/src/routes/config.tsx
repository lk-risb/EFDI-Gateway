import { createFileRoute, redirect } from '@tanstack/react-router'

// The old address of Router settings, kept for bookmarks.
export const Route = createFileRoute('/config')({
  beforeLoad: () => { throw redirect({ to: '/router-settings' }) },
})
