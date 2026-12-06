import { useEffect, useState, type FormEvent } from 'react'
import type { AdminSessionRequest, AdminSessionResponse } from '../../shared/contracts'
import './styles.css'

const API = '/api/v1/admin/session'

export function App() {
  const [session, setSession] = useState<AdminSessionResponse | null>(null)
  const [token, setToken] = useState('')
  const [message, setMessage] = useState('Checking local development session…')

  async function refreshSession() {
    const response = await fetch(API, { credentials: 'include' })
    if (response.ok) {
      setSession((await response.json()) as AdminSessionResponse)
      setMessage('Local development administrator authenticated.')
    } else {
      setSession(null)
      setMessage('No local development admin session.')
    }
  }

  useEffect(() => {
    void refreshSession().catch(() => setMessage('Backend unavailable. Start the loopback API server.'))
  }, [])

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setMessage('Authenticating locally…')
    const request: AdminSessionRequest = { dev_token: token }
    const response = await fetch(API, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(request),
    })
    setToken('')
    if (!response.ok) {
      setMessage('Authentication failed. Check the local development token.')
      return
    }
    setSession((await response.json()) as AdminSessionResponse)
    setMessage('Local development administrator authenticated.')
  }

  async function signOut() {
    await fetch(API, { method: 'DELETE', credentials: 'include' })
    setSession(null)
    setMessage('Signed out of the local development session.')
  }

  return (
    <main className="shell">
      <section className="card" aria-labelledby="page-title">
        <p className="eyebrow">ZNQ NETWORK · ISOLATED LOCAL DEVELOPMENT</p>
        <h1 id="page-title">Gateway foundation</h1>
        <p className="warning">Mock-only foundation. No payments, customer accounts, wallets, or blockchain connections are available.</p>
        <p role="status" aria-live="polite">{message}</p>
        {session ? (
          <div className="session">
            <p>Role: <strong>{session.role}</strong></p>
            <button type="button" onClick={() => void signOut()}>End local session</button>
          </div>
        ) : (
          <form onSubmit={(event) => void signIn(event)}>
            <label htmlFor="dev-token">Local development admin token</label>
            <input
              id="dev-token"
              type="password"
              autoComplete="off"
              minLength={32}
              value={token}
              onChange={(event) => setToken(event.target.value)}
              required
            />
            <button type="submit" disabled={token.length < 32}>Sign in locally</button>
          </form>
        )}
        <p className="note">Do not expose this service beyond loopback. Authentication is disabled outside isolated development.</p>
      </section>
    </main>
  )
}
