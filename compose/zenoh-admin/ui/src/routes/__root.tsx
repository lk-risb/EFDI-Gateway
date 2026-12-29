import { createRootRoute, Outlet, useRouterState } from '@tanstack/react-router'
import { useEffect } from 'react'
import { pageTitle } from '@/lib/nav'
import { useBranding } from '@/store/branding'
import { Toaster } from 'sonner'

export const Route = createRootRoute({
  component: Root,
})

function Root() {
  // Here, not in Layout: the sign-in page has no Layout and needs its own title.
  const pathname = useRouterState({ select: (s) => s.location.pathname })
  const orgName = useBranding((s) => s.orgName)
  useEffect(() => { document.title = `${pageTitle(pathname)} - ${orgName}` }, [pathname, orgName])
  return (
    <>
      <Outlet />
      {/* Raised so a message never sits on a sticky Save bar. */}
      <Toaster richColors closeButton position="bottom-right" offset={{ bottom: 96 }} mobileOffset={{ bottom: 128 }} />
    </>
  )
}
