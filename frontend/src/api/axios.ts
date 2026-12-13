import axios from "axios";
import BASE_URL from "../config";
import { getDeviceId } from "../utils/deviceId";

const instance = axios.create({
  baseURL: BASE_URL + "/api",
});

instance.interceptors.request.use((config: any) => {
  const token = localStorage.getItem("token");

  if (!config.headers) {
    config.headers = {};
  }

  const deviceId = getDeviceId();
  if (deviceId) {
    config.headers["X-Device-Id"] = deviceId;
  }

  if (token) {
    config.headers["Authorization"] = `Bearer ${token}`;
  }

  return config;
});

// Сервер відхиляє токен видаленого чи заблокованого користувача: виходимо, а не лишаємось «увійшли».
instance.interceptors.response.use((response) => response, (error) => {
  if (error?.response?.status === 401 && localStorage.getItem("token")) {
    localStorage.clear();
    window.location.href = "/login";
  }
  return Promise.reject(error);
});

export default instance;