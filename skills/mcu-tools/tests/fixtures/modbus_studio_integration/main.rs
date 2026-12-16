use modbus_runtime::{RegisterArea, RtuSlaveConfig, RuntimeManager};
use serde_json::{json, Value};
use tokio::io::{AsyncBufReadExt, BufReader};

#[tokio::main]
async fn main() {
    let manager = RuntimeManager::new();
    let port = std::env::args().nth(1).expect("isolated PTY path");
    let config: RtuSlaveConfig = serde_json::from_value(json!({
        "port": port, "unitId": 1, "baudRate": 9600,
        "dataBits": 8, "stopBits": 1, "parity": "none"
    })).unwrap();
    manager.start_rtu_slave("isolated-mcu".into(), config).await.unwrap();
    println!("{}", json!({"ready": true}));
    let mut lines = BufReader::new(tokio::io::stdin()).lines();
    while let Some(line) = lines.next_line().await.unwrap() {
        let request: Value = serde_json::from_str(&line).unwrap();
        let response = match request["cmd"].as_str().unwrap() {
            "set" => {
                let area: RegisterArea = serde_json::from_value(request["area"].clone()).unwrap();
                manager.set_slave_register("isolated-mcu", area,
                    request["address"].as_u64().unwrap() as u16,
                    request["value"].as_u64().unwrap() as u16).await.unwrap();
                json!({"ok": true})
            }
            "snapshot" => serde_json::to_value(manager.get_slave_snapshot("isolated-mcu").await.unwrap()).unwrap(),
            "logs" => serde_json::to_value(manager.get_frame_logs()).unwrap(),
            "quit" => {
                manager.stop_slave("isolated-mcu").await.unwrap();
                break;
            }
            _ => panic!("unknown test command"),
        };
        println!("{}", response);
    }
}
