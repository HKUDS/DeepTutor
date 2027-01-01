import { useRouter } from 'expo-router';
import { useAppSession } from '../src/appSession';
import { LoginScreen } from '../src/screens/LoginScreen';

export default function LoginRoute() {
  const router = useRouter();
  const session = useAppSession();
  if (session.phase !== 'login' || !session.origin) return null;
  return (
    <LoginScreen
      origin={session.origin}
      busy={session.busy}
      error={session.error}
      onDirect={() => router.dismissTo('/')}
      onSignIn={session.login}
      onChangeServer={session.disconnect}
    />
  );
}
