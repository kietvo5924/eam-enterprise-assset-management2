// Đối chiếu tín hiệu Bluetooth tại máy.
import 'dart:async';
import 'dart:math' as math;
import 'package:flutter/foundation.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';

/// BleScanResult: Represents the outcome of an ESP32 BLE Beacon detection.
class BleScanResult {
  final bool isFound;
  final bool isBluetoothOff;
  final String beaconId;
  final int rssi;
  final double distanceMeters;
  final bool isWithinRange;
  final String message;

  // Đóng gói kết quả quét tín hiệu.
  const BleScanResult({
    required this.isFound,
    this.isBluetoothOff = false,
    required this.beaconId,
    required this.rssi,
    required this.distanceMeters,
    required this.isWithinRange,
    required this.message,
  });

  // Trả kết quả chưa tìm thấy máy.
  factory BleScanResult.notFound([String? customMessage]) {
    return BleScanResult(
      isFound: false,
      isBluetoothOff: false,
      beaconId: '',
      rssi: -999,
      distanceMeters: 999.0,
      isWithinRange: false,
      message: customMessage ?? 'Không tìm thấy sóng ESP32 của máy móc. Vui lòng bật nguồn ESP32 và lại gần máy để đạt ngưỡng RSSI >= -92 dBm (~15,09 m lý thuyết)!',
    );
  }

  // Báo Bluetooth đang tắt.
  factory BleScanResult.bluetoothOff([String? customMessage]) {
    return BleScanResult(
      isFound: false,
      isBluetoothOff: true,
      beaconId: '',
      rssi: -999,
      distanceMeters: 999.0,
      isWithinRange: false,
      message: customMessage ?? 'Bluetooth trên điện thoại đang TẮT. Vui lòng bật Bluetooth để định vị máy móc!',
    );
  }

  // Trả kết quả phát hiện thiết bị.
  factory BleScanResult.found({
    required String beaconId,
    required int rssi,
    required double distanceMeters,
    required bool isWithinRange,
    String? message,
  }) {
    return BleScanResult(
      isFound: true,
      isBluetoothOff: false,
      beaconId: beaconId,
      rssi: rssi,
      distanceMeters: distanceMeters,
      isWithinRange: isWithinRange,
      message: message ??
          (isWithinRange
              ? 'Đã nhận diện tín hiệu ESP32 ($rssi dBm ~ ${distanceMeters.toStringAsFixed(1)} m lý thuyết)'
              : 'Tín hiệu ESP32 quá yếu ($rssi dBm < -92 dBm, ~${distanceMeters.toStringAsFixed(1)} m lý thuyết). Vui lòng lại gần máy!'),
    );
  }
}

/// Dịch vụ phát hiện thiết bị BLE
/// Implements pure math Log-Distance Path Loss Model:
///   d = 10 ^ ((A - RSSI) / (10 * n))
/// with nominal Measured Power at 1m A = -59 dBm, Path Loss Exponent n = 2.8.
/// Conservative authentication cutoff synced with Backend:
///   -110 <= RSSI <= -15 dBm AND RSSI >= -92 dBm (theoretical ~15.09m) AND d <= 50.0m nominal cap.
class BleBeaconService {
  static const double defaultMeasuredPower = -59.0; // A in dBm
  static const double defaultPathLossExponent = 2.8; // n in industrial factory
  static const double defaultMaxRadiusMeters = 50.0; // Nominal coverage cap
  static const double effectiveAuthRadiusMeters = 15.09; // Theoretical d at -92 dBm
  static const int defaultRssiThreshold = -92; // Conservative auth cutoff synced with Backend
  static const int minValidRssi = -110;
  static const int maxValidRssi = -15;
  static const String universalBeaconUuid = 'e2c56db5-dffb-48d2-b060-d0f5a71096e0';
  static const String universalBeaconName = 'EAM-UNIVERSAL-BEACON';
  static const String sensorBeaconName = 'EAM-BEACON-P102';

  // Test injection hook for simulated RSSI and Embedding
  static int? simulatedRssi;
  static bool? simulatedBeaconFound;
  static List<double>? simulatedEmbedding;

  /// Pure mathematical log-distance path loss calculation:
  /// d = 10 ^ ((A - RSSI) / (10 * n))
  // Ước lượng khoảng cách từ tín hiệu thu được.
  static double calculateDistance(
    int rssi, {
    double measuredPower = defaultMeasuredPower,
    double pathLossExponent = defaultPathLossExponent,
  }) {
    if (pathLossExponent <= 0.0) {
      throw ArgumentError('Path loss exponent must be strictly positive');
    }
    final exponent = (measuredPower - rssi) / (10.0 * pathLossExponent);
    final distance = math.pow(10.0, exponent).toDouble();
    return double.parse(distance.toStringAsFixed(2));
  }

  /// Verifies if RSSI meets both conservative RSSI cutoff (>= -92 dBm) and nominal radius cap.
  /// Synced identically with Backend proximity_engine.verify_ble_proximity.
  // Đối chiếu phạm vi hiện diện.
  static bool isWithinProximity(
    int rssi, {
    double maxRadiusMeters = defaultMaxRadiusMeters,
    double measuredPower = defaultMeasuredPower,
    double pathLossExponent = defaultPathLossExponent,
    int rssiThreshold = defaultRssiThreshold,
  }) {
    // Loại tín hiệu không hợp lệ trước khi ước lượng khoảng cách.
    if (rssi == 0 || rssi < minValidRssi || rssi > maxValidRssi) {
      return false;
    }
    if (rssi < rssiThreshold) {
      return false;
    }
    final dist = calculateDistance(
      rssi,
      measuredPower: measuredPower,
      pathLossExponent: pathLossExponent,
    );
    return dist <= maxRadiusMeters;
  }

  /// Dot product of two vectors (Pure from-scratch linear algebra)
  // Tính tích vô hướng.
  static double dotProduct(List<double> u, List<double> v) {
    if (u.length != v.length) {
      throw ArgumentError('Vectors must have identical dimensions');
    }
    double sum = 0.0;
    for (int i = 0; i < u.length; i++) {
      if (u[i].isNaN || u[i].isInfinite || v[i].isNaN || v[i].isInfinite) {
        return 0.0;
      }
      sum += u[i] * v[i];
    }
    return sum.isNaN || sum.isInfinite ? 0.0 : sum;
  }

  /// Chuẩn Euclid L2 của vectơ
  // Tính độ dài vectơ.
  static double l2Norm(List<double> v) {
    double sumSq = 0.0;
    for (int i = 0; i < v.length; i++) {
      if (v[i].isNaN || v[i].isInfinite) {
        return 0.0;
      }
      sumSq += v[i] * v[i];
    }
    if (sumSq.isNaN || sumSq.isInfinite || sumSq <= 0.0) {
      return 0.0;
    }
    return math.sqrt(sumSq);
  }

  /// Tự tính độ tương đồng cosin
  /// Cos(u, v) = (u . v) / (||u|| * ||v||)
  // Đo độ tương đồng theo hướng của hai vectơ.
  static double cosineSimilarity(List<double> u, List<double> v) {
    if (u.length != v.length || u.isEmpty) {
      return 0.0;
    }
    final normU = l2Norm(u);
    final normV = l2Norm(v);
    if (normU < 1e-9 || normV < 1e-9 || normU.isNaN || normV.isNaN || normU.isInfinite || normV.isInfinite) {
      return 0.0;
    }
    final dot = dotProduct(u, v);
    final denom = normU * normV;
    if (denom <= 0.0 || denom.isNaN || denom.isInfinite) {
      return 0.0;
    }
    final sim = dot / denom;
    if (sim.isNaN || sim.isInfinite) {
      return 0.0;
    }
    return math.max(-1.0, math.min(1.0, sim));
  }

  /// Helper nhận diện chính xác ESP32 Beacon của hệ thống EAM (Universal Minor=100 & Sensor v3.3 Minor=102)
  /// Loại bỏ nhận diện nhầm thiết bị Apple khác và tôn trọng custom UUID nếu thiết bị có cấu hình riêng.
  // Kiểm tra mã thiết bị phát.
  static bool isMatchingBeacon(ScanResult r, String cleanTargetUuid) {
    final universalClean = universalBeaconUuid.toLowerCase().replaceAll('-', '');
    final bool isUniversalTarget = cleanTargetUuid.isEmpty || cleanTargetUuid == universalClean;

    // 1. Kiểm tra Tên thiết bị quảng bá
    final name = '${r.device.advName} ${r.advertisementData.advName}'.toUpperCase();
    if (name.contains('EAM-UNIVERSAL-BEACON')) {
      return true;
    }
    if (isUniversalTarget &&
        (name.contains('EAM-') ||
            name.contains('ESP32-ASSET-BEACON') ||
            name.contains('ESP32'))) {
      return true;
    }

    // Tiền tố nhận diện 4-byte đầu của target UUID
    final prefix4 = cleanTargetUuid.length >= 8 ? cleanTargetUuid.substring(0, 8) : 'e2c56db5';

    // 2. Kiểm tra Manufacturer Data: phải chứa đúng UUID (hoặc Major=1, Minor=100/102 khi target là Universal)
    for (final entry in r.advertisementData.manufacturerData.entries) {
      final List<int> bytes = entry.value;
      if (bytes.isEmpty) continue;

      final hex = bytes.map((b) => b.toRadixString(16).padLeft(2, '0')).join().toLowerCase();
      final revHex = bytes.reversed.map((b) => b.toRadixString(16).padLeft(2, '0')).join().toLowerCase();

      if (hex.contains(cleanTargetUuid) || revHex.contains(cleanTargetUuid)) {
        return true;
      }
      if (isUniversalTarget && (hex.contains(prefix4) || revHex.contains(prefix4))) {
        return true;
      }

      // Khớp Major=1 (0x0001) và Minor=100 (0x0064 Universal) hoặc Minor=102 (0x0066 Sensor v3.3)
      if (isUniversalTarget && bytes.length >= 22) {
        for (int i = 0; i <= bytes.length - 4; i++) {
          final isMajor1 = (bytes[i] == 0 && bytes[i + 1] == 1) || (bytes[i] == 1 && bytes[i + 1] == 0);
          final isMinor100 = (bytes[i + 2] == 0 && bytes[i + 3] == 100) || (bytes[i + 2] == 100 && bytes[i + 3] == 0);
          final isMinor102 = (bytes[i + 2] == 0 && bytes[i + 3] == 102) || (bytes[i + 2] == 102 && bytes[i + 3] == 0);
          if (isMajor1 && (isMinor100 || isMinor102)) {
            return true;
          }
        }
      }
    }

    // 3. Kiểm tra Service UUIDs
    for (final s in r.advertisementData.serviceUuids) {
      final sClean = s.str.toLowerCase().replaceAll('-', '');
      if (sClean == cleanTargetUuid || (isUniversalTarget && sClean.contains(prefix4))) {
        return true;
      }
    }

    // 4. Kiểm tra Service Data
    for (final sData in r.advertisementData.serviceData.entries) {
      final sHex = sData.value.map((b) => b.toRadixString(16).padLeft(2, '0')).join().toLowerCase();
      if (sHex.contains(cleanTargetUuid) || (isUniversalTarget && sHex.contains(prefix4))) {
        return true;
      }
    }

    return false;
  }

  /// Quét sóng BLE thực tế đồng bộ điều kiện xác thực với Backend (RSSI >= -92 dBm)
  // Quét thiết bị phát tại máy.
  // TRA CỨU | Quét Bluetooth BLE để tìm thiết bị phát tín hiệu ở máy.
  Future<BleScanResult> scanForBeacon({
    String? targetUuid,
    Duration timeout = const Duration(seconds: 4),
  }) async {
    // Nếu có tiêm kiểm thử test
    if (simulatedBeaconFound == false) {
      return BleScanResult.notFound();
    }
    if (simulatedBeaconFound == true) {
      final rssi = simulatedRssi ?? -68;
      final dist = calculateDistance(rssi);
      return BleScanResult.found(
        beaconId: (targetUuid != null && targetUuid.isNotEmpty) ? targetUuid : universalBeaconName,
        rssi: rssi,
        distanceMeters: dist,
        isWithinRange: isWithinProximity(rssi),
      );
    }

    try {
      // 1. Kiểm tra hỗ trợ phần cứng Bluetooth
      final isSupported = await FlutterBluePlus.isSupported;
      if (!isSupported) {
        return BleScanResult.notFound('Thiết bị này không hỗ trợ Bluetooth BLE.');
      }

      // 2. Kiểm tra xem Bluetooth có đang BẬT không
      final adapterState = await FlutterBluePlus.adapterState.first;
      if (adapterState != BluetoothAdapterState.on) {
        return BleScanResult.bluetoothOff(
          'Bluetooth trên điện thoại đang TẮT. Vui lòng bật Bluetooth để định vị máy móc!'
        );
      }

      // 3. Chuẩn hóa target UUID
      final cleanTargetUuid = (targetUuid != null && targetUuid.isNotEmpty ? targetUuid : universalBeaconUuid)
          .toLowerCase()
          .replaceAll('-', '')
          .trim();

      final completer = Completer<BleScanResult>();
      StreamSubscription? subscription;
      Timer? timer;
      ScanResult? bestWeakMatch;

      // Lấy mã phát cần tìm.
      String resolveBeaconId(ScanResult r) {
        if (targetUuid != null && targetUuid.isNotEmpty) {
          return targetUuid;
        }
        return r.device.advName.isNotEmpty ? r.device.advName : universalBeaconName;
      }

      subscription = FlutterBluePlus.onScanResults.listen((results) {
        for (final r in results) {
          debugPrint('BLE Seen: "${r.device.advName}" | RSSI: ${r.rssi} | mfg: ${r.advertisementData.manufacturerData.keys}');
          if (isMatchingBeacon(r, cleanTargetUuid)) {
            // Chỉ đối chiếu độ gần sau khi đã nhận diện thiết bị phát.
            if (isWithinProximity(r.rssi)) {
              if (!completer.isCompleted) {
                final dist = calculateDistance(r.rssi);
                completer.complete(BleScanResult.found(
                  beaconId: resolveBeaconId(r),
                  rssi: r.rssi,
                  distanceMeters: dist,
                  isWithinRange: true,
                ));
              }
            } else if (bestWeakMatch == null || r.rssi > bestWeakMatch!.rssi) {
              bestWeakMatch = r;
            }
          }
        }
      });

      // Bắt đầu quét BLE
      await FlutterBluePlus.startScan(
        timeout: timeout,
        androidUsesFineLocation: true,
      );

      // Timer dự phòng khi hết thời gian mà không thấy Beacon đạt ngưỡng -92 dBm
      timer = Timer(timeout, () {
        if (!completer.isCompleted) {
          if (bestWeakMatch != null) {
            final weak = bestWeakMatch!;
            completer.complete(BleScanResult.found(
              beaconId: resolveBeaconId(weak),
              rssi: weak.rssi,
              distanceMeters: calculateDistance(weak.rssi),
              isWithinRange: false,
            ));
          } else {
            completer.complete(BleScanResult.notFound(
              'Không tìm thấy tín hiệu ESP32 của máy móc đạt ngưỡng -92 dBm (~15,09 m lý thuyết). Vui lòng lại gần máy!'
            ));
          }
        }
      });

      final result = await completer.future;
      timer.cancel();
      try {
        await FlutterBluePlus.stopScan();
        await subscription.cancel();
      } catch (_) {}

      return result;
    } catch (e) {
      debugPrint('BLE Scan Error: $e');
      return BleScanResult.notFound(
        'Lỗi quét Bluetooth: ${e.toString().replaceAll('Exception:', '').trim()}'
      );
    }
  }
}
