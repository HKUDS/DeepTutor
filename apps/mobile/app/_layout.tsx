import { Stack, usePathname } from 'expo-router';
import { StatusBar } from 'expo-status-bar';
import { AppSessionProvider, useAppSession } from '../src/appSession';
import { ChatRuntimeProvider } from '../src/chatSession';
import { useTheme } from '../src/theme/useTheme';

const chatRouteId = () => 'chat';
const sessionsRouteId = () => 'sessions';
const knowledgeRouteId = () => 'knowledge';

function SessionStack() {
  const { phase } = useAppSession();
  const theme = useTheme();

  return (
    <>
      <StatusBar style="auto" />
      <Stack
        screenOptions={{
          contentStyle: { backgroundColor: theme.background },
          headerStyle: { backgroundColor: theme.surface },
          headerTintColor: theme.text,
        }}
      >
        <Stack.Screen name="backend" options={{ headerShown: false }} />
        <Stack.Screen name="index" options={{ headerShown: false }} />
        <Stack.Protected guard={phase === 'connect'}>
          <Stack.Screen name="server" options={{ headerShown: false }} />
        </Stack.Protected>
        <Stack.Protected guard={phase === 'login'}>
          <Stack.Screen name="login" options={{ headerShown: false }} />
        </Stack.Protected>
        <Stack.Protected guard={phase === 'chat'}>
          <Stack.Screen
            name="chat"
            dangerouslySingular={chatRouteId}
            options={{ headerShown: false }}
          />
          <Stack.Screen
            name="sessions"
            dangerouslySingular={sessionsRouteId}
            options={{ headerShown: false }}
          />
          <Stack.Screen
            name="knowledge/index"
            dangerouslySingular={knowledgeRouteId}
            options={{ headerShown: false }}
          />
          <Stack.Screen
            name="knowledge/detail"
            options={{ headerShown: false }}
          />
          <Stack.Screen name="settings" options={{ title: 'Settings' }} />
        </Stack.Protected>
      </Stack>
    </>
  );
}

export default function RootLayout() {
  const backendEnabled = usePathname() !== "/";
  return (
    <AppSessionProvider enabled={backendEnabled}>
      <ChatRuntimeProvider enabled={backendEnabled}>
        <SessionStack />
      </ChatRuntimeProvider>
    </AppSessionProvider>
  );
}
