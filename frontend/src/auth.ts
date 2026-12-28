import {
  AuthenticationDetails, CognitoUser, CognitoUserPool, type CognitoUserSession,
} from 'amazon-cognito-identity-js'

const pool = new CognitoUserPool({
  UserPoolId: import.meta.env.VITE_COGNITO_USER_POOL_ID ?? 'us-east-1_placeholder',
  ClientId: import.meta.env.VITE_COGNITO_CLIENT_ID ?? 'placeholder',
})

export function signIn(email: string, password: string): Promise<void> {
  const user = new CognitoUser({ Username: email, Pool: pool })
  const details = new AuthenticationDetails({ Username: email, Password: password })
  return new Promise((resolve, reject) =>
    user.authenticateUser(details, {
      onSuccess: () => resolve(),
      onFailure: reject,
      newPasswordRequired: () =>
        reject(new Error('Password change required. Set a permanent password in Cognito first.')),
    }),
  )
}

export function signOut() {
  pool.getCurrentUser()?.signOut()
}

/** Returns a valid ID token (auto-refreshing) or null when signed out. */
export function getToken(): Promise<string | null> {
  const user = pool.getCurrentUser()
  if (!user) return Promise.resolve(null)
  return new Promise((resolve) =>
    user.getSession((err: Error | null, s: CognitoUserSession | null) =>
      resolve(!err && s?.isValid() ? s.getIdToken().getJwtToken() : null),
    ),
  )
}
