import React, { useEffect, useRef, useState } from "react";
import { Button, StyleSheet, Text, TextInput, View } from "react-native";

// Set this to the machine running the backend, e.g. http://192.168.1.5:8000
const API_URL = "http://192.168.1.100:8000";
const SEEDED_CALLER = "+910000000001";
const ASHA_LISTENER_ID = 1;

async function api(path, { method = "GET", token, body } = {}) {
  const res = await fetch(API_URL + path, {
    method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
  return data;
}

export default function App() {
  const [screen, setScreen] = useState("login");
  const [phone] = useState(SEEDED_CALLER);
  const [devCode, setDevCode] = useState("");
  const [code, setCode] = useState("");
  const [token, setToken] = useState(null);
  const [balance, setBalance] = useState(null);
  const [call, setCall] = useState(null);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");
  const heartbeatRef = useRef(null);
  const requestIdRef = useRef(null);

  const requestOtp = async () => {
    setError("");
    const r = await api("/auth/otp/request", { method: "POST", body: { phone } });
    setDevCode(r.dev_code); // dev-only: no real SMS is sent
  };

  const verifyOtp = async () => {
    setError("");
    try {
      const r = await api("/auth/otp/verify", { method: "POST", body: { phone, code } });
      setToken(r.token);
      const w = await api("/wallet", { token: r.token });
      setBalance(w.balance);
      setScreen("wallet");
    } catch (e) {
      setError(e.message);
    }
  };

  const topUp = async () => {
    const w = await api("/wallet/topups", { method: "POST", token, body: { amount: 5 } });
    setBalance(w.balance);
  };

  const startCall = async () => {
    if (starting) return; // double-tap safe on the client...
    setStarting(true);
    setError("");
    try {
      if (!requestIdRef.current) requestIdRef.current = `${Date.now()}-${Math.random()}`;
      const c = await api("/calls", {
        method: "POST",
        token,
        body: { listener_id: ASHA_LISTENER_ID, client_request_id: requestIdRef.current }, // ...and idempotent on the server
      });
      setCall(c);
      setScreen("call");
    } catch (e) {
      setError(e.message);
    } finally {
      setStarting(false);
    }
  };

  const endCall = async () => {
    if (!call) return;
    const r = await api(`/calls/${call.id}/end`, { method: "POST", token });
    setBalance(r.balance);
    setCall(null);
    setScreen("wallet");
  };

  useEffect(() => {
    if (screen === "call" && call) {
      heartbeatRef.current = setInterval(async () => {
        try {
          const r = await api(`/calls/${call.id}/heartbeat`, { method: "POST", token });
          setCall((prev) => (prev ? { ...prev, elapsed_seconds: r.elapsed_seconds, billed: r.billed } : prev));
          setBalance(r.balance);
          if (r.status !== "active") {
            clearInterval(heartbeatRef.current);
            setCall(null);
            setScreen("wallet");
          }
        } catch (e) {
          clearInterval(heartbeatRef.current);
          setError(e.message);
          setScreen("wallet");
        }
      }, 15000);
      return () => clearInterval(heartbeatRef.current);
    }
  }, [screen, call?.id]);

  if (screen === "login") {
    return (
      <View style={styles.container}>
        <Text style={styles.title}>Pulse</Text>
        <Text>Caller: {phone}</Text>
        <Button title="Send OTP (mock SMS)" onPress={requestOtp} />
        {devCode ? <Text style={styles.dev}>Dev code: {devCode}</Text> : null}
        <TextInput
          style={styles.input}
          placeholder="Enter OTP"
          keyboardType="number-pad"
          value={code}
          onChangeText={setCode}
        />
        <Button title="Verify & log in" onPress={verifyOtp} />
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </View>
    );
  }

  if (screen === "wallet") {
    return (
      <View style={styles.container}>
        <Text style={styles.title}>Wallet</Text>
        <Text style={styles.balance}>Balance: ₹{balance}</Text>
        <Button title="Top up ₹5 (mock)" onPress={topUp} />
        <View style={{ height: 16 }} />
        <Button title={starting ? "Starting..." : "Call Asha"} onPress={startCall} disabled={starting} />
        {error ? <Text style={styles.error}>{error}</Text> : null}
      </View>
    );
  }

  return (
    <View style={styles.container}>
      <Text style={styles.title}>In call with Asha</Text>
      <Text style={styles.balance}>Elapsed: {call?.elapsed_seconds ?? 0}s</Text>
      <Text style={styles.balance}>Balance (server): ₹{balance}</Text>
      <Text>Billed so far: ₹{call?.billed ?? 0}</Text>
      <View style={{ height: 16 }} />
      <Button title="End call" onPress={endCall} color="#c00" />
      {error ? <Text style={styles.error}>{error}</Text> : null}
    </View>
  );
}

const styles = StyleSheet.create({
  container: { flex: 1, justifyContent: "center", padding: 24, gap: 12 },
  title: { fontSize: 28, fontWeight: "700", marginBottom: 12 },
  balance: { fontSize: 20 },
  input: { borderWidth: 1, borderColor: "#999", borderRadius: 6, padding: 10 },
  dev: { color: "#555", fontStyle: "italic" },
  error: { color: "#c00" },
});
