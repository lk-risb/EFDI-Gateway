import {toast} from 'sonner'
import {useNotifications} from '@/store/notifications'
import {plainError} from '@/lib/errors'

export const notify = {
  success: (message: string) => {
    const text = message.trim() || 'Operation succeeded'
    toast.success(text)
    useNotifications.getState().push('success', text)
  },
  info: (message: string) => {
    toast.info(message)
    useNotifications.getState().push('success', message)
  },
  // An error stays until it is closed. The same text again replaces its own toast instead of stacking.
  error: (message: string) => {
    const text = plainError(message)
    toast.error(text, {id: text, duration: Infinity})
    useNotifications.getState().push('error', text)
  },
}
