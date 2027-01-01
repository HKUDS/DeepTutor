import { router } from 'expo-router';
import { DirectChat } from '../src/screens/DirectChat';

export default function IndexRoute() {
  return <DirectChat openServer={() => router.push('/backend')} />;
}
