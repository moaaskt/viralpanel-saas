import { createFileRoute, useNavigate } from '@tanstack/react-router'
import { useState } from 'react'
import { Loader2 } from 'lucide-react'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { useAuthStore } from '@/stores/auth-store'

export const Route = createFileRoute('/sign-in')({
  validateSearch: (search: Record<string, unknown>) => ({
    redirect:
      typeof search.redirect === 'string' ? search.redirect : undefined,
  }),
  component: SignInPage,
})

/** Volta para a página pedida no login, só se for da mesma origem. */
function resolveSafeRedirect(raw: string | undefined): string | null {
  if (!raw) return null
  try {
    const url = new URL(raw, window.location.origin)
    if (url.origin !== window.location.origin) return null
    return url.pathname + url.search + url.hash
  } catch {
    return null
  }
}

function SignInPage() {
  const navigate = useNavigate()
  const search = Route.useSearch()
  const { auth } = useAuthStore()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    setError(null)
    setLoading(true)
    try {
      await auth.login(email.trim(), password)
      const target = resolveSafeRedirect(search.redirect)
      if (target) {
        window.location.assign(target)
      } else {
        void navigate({ to: '/', replace: true })
      }
    } catch {
      setError('E-mail ou senha inválidos.')
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className='flex min-h-svh items-center justify-center p-4'>
      <Card className='w-full max-w-sm rounded-xl border border-border/80 bg-card shadow-xs'>
        <CardHeader className='p-5 pb-3'>
          <CardTitle className='text-lg font-bold'>Entrar no ViralPanel</CardTitle>
          <CardDescription className='text-xs mt-0.5'>
            Use o e-mail e a senha do seu usuário.
          </CardDescription>
        </CardHeader>
        <CardContent className='p-5 pt-0'>
          <form onSubmit={(e) => void handleSubmit(e)} className='space-y-4'>
            <div className='space-y-1.5'>
              <Label htmlFor='email'>E-mail</Label>
              <Input
                id='email'
                type='email'
                autoComplete='email'
                placeholder='voce@exemplo.com'
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                required
              />
            </div>
            <div className='space-y-1.5'>
              <Label htmlFor='password'>Senha</Label>
              <Input
                id='password'
                type='password'
                autoComplete='current-password'
                placeholder='••••••••'
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
              />
            </div>
            {error && (
              <p role='alert' className='text-xs font-medium text-rose-600 dark:text-rose-400'>
                {error}
              </p>
            )}
            <Button type='submit' disabled={loading} className='w-full gap-2'>
              {loading && <Loader2 className='size-4 animate-spin' />}
              {loading ? 'Entrando…' : 'Entrar'}
            </Button>
          </form>
        </CardContent>
      </Card>
    </div>
  )
}
