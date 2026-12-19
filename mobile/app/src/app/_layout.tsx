import { Stack } from 'expo-router/stack';
import { StatusBar } from 'expo-status-bar';
import { ConnectionProvider } from '@/components/connection-provider';
import { colors, type } from '@/theme';

export default function RootLayout() {
  return (
    <ConnectionProvider>
      <StatusBar style="light" />
      <Stack screenOptions={{
        headerStyle: { backgroundColor: colors.background },
        headerTintColor: colors.text,
        headerTitleStyle: type.brand,
        headerShadowVisible: false,
        contentStyle: { backgroundColor: colors.background },
      }}>
        <Stack.Screen name="index" options={{ title: 'ChartFinance', headerShown: false, animation: 'none' }} />
        <Stack.Screen name="workspace" options={{ title: 'ChartFinance', animation: 'none' }} />
      </Stack>
    </ConnectionProvider>
  );
}
