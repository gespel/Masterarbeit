import torch
import numpy
import pandas
import tqdm
import argparse
import ipaddress
import time
from torch.utils.data import DataLoader

FEATURE_COLUMNS = ["Number of Packets", "Source Port", "Destination Port", "Average Packet Size", "Minimum Packet Size", "Maximum Packet Size", "Total Bytes", "IAT Min", "IAT Max", "IAT Mean", "RST", "PSH", "FIN", "URG"]
LOG_SCALED_COLUMNS = ["Total Bytes", "IAT Min", "IAT Max", "IAT Mean"]

Q_SHIFT = 15
Q_SCALE = 1 << Q_SHIFT
Q_MIN, Q_MAX = -(1 << 15), (1 << 15) - 1
DEVICE_THRESHOLD_Q = 1 << (Q_SHIFT - 1)
U32_MAX = 0xFFFFFFFF


def f_lin(v, shift):
    v = numpy.asarray(v, dtype=numpy.int64)
    return numpy.where(v > (Q_MAX >> shift), Q_MAX, v << shift)


def f_log2(v):
    v = numpy.asarray(v, dtype=numpy.int64)
    msb = numpy.zeros_like(v)
    for k in range(1, 32):
        msb += (v >> k) > 0
    frac = ((v << (32 - msb)) & U32_MAX) >> 22
    return numpy.where(v <= 1, 0, (msb << 10) | frac)


def _u32(values):
    v = numpy.nan_to_num(numpy.asarray(values, dtype=numpy.float64), nan=0.0, posinf=0.0, neginf=0.0)
    return numpy.clip(v, 0, U32_MAX).astype(numpy.int64)


def device_features(df):
    n = _u32(df["Number of Packets"])
    src_port = _u32(df["Source Port"])
    dst_port = _u32(df["Destination Port"])

    if "Source IP" in df.columns and "Destination IP" in df.columns:
        src_ip = numpy.array([int(ipaddress.IPv4Address(ip)) for ip in df["Source IP"]], dtype=numpy.int64)
        dst_ip = numpy.array([int(ipaddress.IPv4Address(ip)) for ip in df["Destination IP"]], dtype=numpy.int64)
        swap = (src_ip > dst_ip) | ((src_ip == dst_ip) & (src_port > dst_port))
        src_port, dst_port = numpy.where(swap, dst_port, src_port), numpy.where(swap, src_port, dst_port)

    total_bytes = _u32(df["Total Bytes"])
    pkt_min = numpy.minimum(_u32(df["Minimum Packet Size"]), 0xFFFF)
    pkt_max = numpy.minimum(_u32(df["Maximum Packet Size"]), 0xFFFF)

    iat_min = _u32(numpy.rint(df["IAT Min"].to_numpy(dtype=numpy.float64) * 1e6))
    iat_max = _u32(numpy.rint(df["IAT Max"].to_numpy(dtype=numpy.float64) * 1e6))
    iat_mean = _u32(numpy.floor(df["IAT Mean"].to_numpy(dtype=numpy.float64) * 1e6 + 1e-3))

    return numpy.stack([
        f_lin(n, 8),
        f_lin(src_port >> 1, 0),
        f_lin(dst_port >> 1, 0),
        f_lin(total_bytes // numpy.maximum(n, 1), 4),
        f_lin(pkt_min, 4),
        f_lin(pkt_max, 4),
        f_log2(total_bytes),
        f_log2(iat_min),
        f_log2(iat_max),
        f_log2(iat_mean),
        f_lin(_u32(df["RST"]), 8),
        f_lin(_u32(df["PSH"]), 8),
        f_lin(_u32(df["FIN"]), 8),
        f_lin(_u32(df["URG"]), 8),
    ], axis=1).astype(numpy.int64)


def normalize_training_data(df):
    features = pandas.DataFrame(device_features(df) / Q_SCALE, columns=FEATURE_COLUMNS, index=df.index)
    return pandas.concat([features, df[["Label", "Attack Type"]]], axis=1)


def _ste(x, q):
    return x + (q - x).detach()


def _fake_q(t):
    return _ste(t, torch.clamp(torch.round(t * Q_SCALE), Q_MIN, Q_MAX) / Q_SCALE)


class QLinear(torch.nn.Linear):

    def forward(self, x):
        acc = torch.nn.functional.linear(x, _fake_q(self.weight))
        acc = _ste(acc, torch.floor(acc * Q_SCALE) / Q_SCALE)
        return acc + _fake_q(self.bias)


class QReLU(torch.nn.Module):

    def forward(self, x):
        return torch.clamp(x, 0, Q_MAX / Q_SCALE)

class AnomalyDetectionNet(torch.nn.Module):
    def __init__(self, input_vector_size=14):
        super().__init__()
        self.layers = torch.nn.Sequential(
            QLinear(input_vector_size, 32),
            QReLU(),
            QLinear(32, 16),
            QReLU(),
            QLinear(16, 8),
            QReLU(),
            QLinear(8, 4),
            QReLU(),
            QLinear(4, 8),
            QReLU(),
            QLinear(8, 32),
            QReLU(),
            QLinear(32, input_vector_size)
        )
        self.double()
        self.clip_parameters()

    def forward(self, x):
        return self.layers(x.to(torch.float64))

    @torch.no_grad()
    def clip_parameters(self):
        for p in self.parameters():
            p.clamp_(Q_MIN / Q_SCALE, Q_MAX / Q_SCALE)

    def fit(self, training_data, epochs=200, learning_rate=0.001, batch_size=32, pos_weight=None):
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        print(f"Training on {device}.")
        self.to(device)
        self.train()
        optimizer = torch.optim.Adam(self.parameters(), lr=learning_rate)
        loss_fn = torch.nn.MSELoss()
        dataloader = DataLoader(training_data, batch_size=batch_size, shuffle=True)
        for epoch in tqdm.tqdm(range(epochs), desc="Training Epochs"):
            total_loss = 0
            for x, y in tqdm.tqdm(dataloader, leave=False):
                x, y = x.to(device), y.to(device)
                optimizer.zero_grad()
                y_pred = self.forward(x)
                loss = loss_fn(y_pred, y.to(y_pred.dtype))
                loss.backward()
                optimizer.step()
                self.clip_parameters()
                total_loss += loss.item()
            tqdm.tqdm.write(f"Epoch {epoch+1}/{epochs} completed. average loss: {total_loss/len(dataloader)}")
        self.to("cpu")
        self.eval()
        print("Training finished.")

class AttackDetectionNet(torch.nn.Module):
    def __init__(self, input_vector_size=14, dpa_model: bool = True):
        super().__init__()
        self.dpa_model = dpa_model
        if dpa_model:
            self.layers = torch.nn.Sequential(
                QLinear(input_vector_size, 64),
                QReLU(),
                QLinear(64, 128),
                QReLU(),
                QLinear(128, 256),
                QReLU(),
                QLinear(256, 128),
                QReLU(),
                QLinear(128, 64),
                QReLU(),
                QLinear(64, 32),
                QReLU(),
                QLinear(32, 16),
                QReLU(),
                QLinear(16, 8),
                QReLU(),
                QLinear(8, 4),
                QReLU(),
                QLinear(4, 1)
            )
        else:
            self.layers = torch.nn.Sequential(
                torch.nn.Linear(input_vector_size, 64),
                torch.nn.ReLU(),
                torch.nn.Linear(64, 128),
                torch.nn.ReLU(),
                torch.nn.Linear(128, 256),
                torch.nn.ReLU(),
                torch.nn.Linear(256, 128),
                torch.nn.ReLU(),
                torch.nn.Linear(128, 64),
                torch.nn.ReLU(),
                torch.nn.Linear(64, 32),
                torch.nn.ReLU(),
                torch.nn.Linear(32, 16),
                torch.nn.ReLU(),
                torch.nn.Linear(16, 8),
                torch.nn.ReLU(),
                torch.nn.Linear(8, 4),
                torch.nn.ReLU(),
                torch.nn.Linear(4, 1)
            )
        self.double()
        self.clip_parameters()

    def forward(self, x):
        return self.layers(x.to(torch.float64)) - DEVICE_THRESHOLD_Q / Q_SCALE

    @torch.no_grad()
    def clip_parameters(self):
        if not self.dpa_model:
            return
        for p in self.parameters():
            p.clamp_(Q_MIN / Q_SCALE, Q_MAX / Q_SCALE)

    def fit(self, training_data, epochs=200, learning_rate=0.001, batch_size=32, pos_weight=None):
        device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        print(f"Training on {device}.")
        self.to(device)
        self.train()
        optimizer = torch.optim.Adam(self.parameters(), lr=learning_rate)
        # pos_weight > 1 gewichtet malicious-Samples staerker, um das Klassenungleichgewicht auszugleichen
        if pos_weight is not None:
            print(f"Using pos_weight={pos_weight:.2f} for malicious samples.")
            pos_weight = torch.tensor(pos_weight, dtype=torch.float64, device=device)
        loss_fn = torch.nn.BCEWithLogitsLoss(pos_weight=pos_weight)
        dataloader = DataLoader(training_data, batch_size=batch_size, shuffle=True)
        for epoch in tqdm.tqdm(range(epochs), desc="Training Epochs"):
            total_loss = 0
            for x, y in tqdm.tqdm(dataloader, leave=False):
                x, y = x.to(device), y.to(device)
                optimizer.zero_grad()
                y_pred = self.forward(x)
                loss = loss_fn(y_pred, y.unsqueeze(1).to(y_pred.dtype))
                loss.backward()
                optimizer.step()
                self.clip_parameters()
                total_loss += loss.item()
            tqdm.tqdm.write(f"Epoch {epoch+1}/{epochs} completed. average loss: {total_loss/len(dataloader)}")
        self.to("cpu")
        self.eval()
        print("Training finished.")


def _export_int16(t):
    return numpy.rint(numpy.clip(t.detach().cpu().numpy().astype(numpy.float64) * Q_SCALE, Q_MIN, Q_MAX)).astype(numpy.int64)


def dpa_inference(model, x):
    a = numpy.asarray(x, dtype=numpy.int64)
    linears = [layer for layer in model.layers if isinstance(layer, torch.nn.Linear)]
    for i, layer in enumerate(linears):
        acc = (a @ _export_int16(layer.weight).T) >> Q_SHIFT
        acc = acc + _export_int16(layer.bias)
        if i < len(linears) - 1:
            acc = numpy.maximum(acc, 0)
        a = numpy.clip(acc, Q_MIN, Q_MAX)
    return a[:, 0]


def print_metrics(name, y_true, y_pred):
    TP = int(((y_true == 1) & (y_pred == 1)).sum())
    FP = int(((y_true == 0) & (y_pred == 1)).sum())
    TN = int(((y_true == 0) & (y_pred == 0)).sum())
    FN = int(((y_true == 1) & (y_pred == 0)).sum())
    overall = TP + FP + TN + FN
    print(f"-> {name} ({overall} samples)")
    if overall == 0:
        print("No validation data available.")
        return
    print(f"TP: {TP} ({TP/overall * 100:.2f} %), FP: {FP} ({FP/overall * 100:.2f} %), TN: {TN} ({TN/overall * 100:.2f} %), FN: {FN} ({FN/overall * 100:.2f} %)")
    precision = TP / (TP + FP) if TP + FP > 0 else None
    recall = TP / (TP + FN) if TP + FN > 0 else None
    print(f"Precision: {precision * 100:.2f} %" if precision is not None else "Precision: N/A (No positive predictions)")
    print(f"Recall: {recall * 100:.2f} %" if recall is not None else "Recall: N/A (No actual positives)")
    if not precision or not recall:
        print("F1 Score: N/A (Cannot compute F1 score)")
    else:
        print(f"F1 Score: {2 * precision * recall / (precision + recall) * 100:.2f} %")


def resolve_pos_weight(value, y_train):
    value = value.lower()
    if value == "none":
        return None
    if value == "auto":
        n_malicious = int(y_train.sum())
        if n_malicious == 0:
            print("WARNING: no malicious samples in the training set, training without pos_weight.")
            return None
        return (len(y_train) - n_malicious) / n_malicious
    return float(value)


def main():
    #tb = TelegramBot()

    argparser = argparse.ArgumentParser(description="Train a neural network for attack detection.")
    argparser.add_argument("--feature_csv", type=str, default="flow_vectors.csv", help="Path to the CSV file containing flow features.")
    argparser.add_argument("--batch_size", type=int, default=32, help="Batch size used during training.")
    argparser.add_argument("--epochs", type=int, default=20, help="Number of Epochs used for training")
    argparser.add_argument("--dry_run", action="store_true", help="If set, the script will train the model but will not save it.")
    argparser.add_argument("--seed", type=int, default=None, help="Random seed for reproducible training.")
    argparser.add_argument("--loop", action="store_true", help="If set, the script will run in a loop, retraining the model every hour.")
    argparser.add_argument("--pos_weight", type=str, default="auto",
                           help="Loss weight for malicious samples: 'auto' (benign/malicious ratio of the training set), 'none' (unweighted) or a number.")
    argparser.add_argument("--model_type", type=str, default="attack_detection", choices=["attack_detection", "anomaly_detection"], help="Type of model to train: 'attack_detection' for binary classification or 'anomaly_detection' for autoencoder-based anomaly detection.")
    argparser.add_argument("--dpa_model", action="store_true", help="If set, the model will be trained with fake-quantization for DPA resistance. Only applicable for attack_detection model type.")
    args = argparser.parse_args()

    if args.seed is not None:
        torch.manual_seed(args.seed)
    if args.model_type == "attack_detection":
        while True:
            #tb.send_message(793377854, "Starting training of the attack detection model.")
            raw_data = pandas.read_csv(args.feature_csv)
            training_data = normalize_training_data(raw_data)
            print(training_data.info())
            #tb.send_message(793377854, f"Training data loaded. {len(training_data)} samples available. Starting training now...")

            x = torch.tensor(training_data[FEATURE_COLUMNS].to_numpy(), dtype=torch.float64)
            y = torch.tensor((training_data["Label"] == "malicious").to_numpy(), dtype=torch.float32)
            #is_ssh = torch.tensor(((raw_data["Source Port"] == 22) | (raw_data["Destination Port"] == 22)).to_numpy())

            # chronological split: flows are appended to the csv in recording order
            split = int(len(x) * 0.8)
            X_train, X_test = x[:split], x[split:]
            y_train, y_test = y[:split], y[split:]
            #ssh_test = is_ssh[split:]
            print(f"Train: {len(y_train)} samples ({int(y_train.sum())} malicious), Test: {len(y_test)} samples ({int(y_test.sum())} malicious)")

            pos_weight = resolve_pos_weight(args.pos_weight, y_train)

            m = AttackDetectionNet(dpa_model=args.dpa_model)
            print(m)
            m.fit(list(zip(X_train, y_train)), batch_size=args.batch_size, epochs=args.epochs, pos_weight=pos_weight)

            if not args.dry_run:
                torch.save(m, f"ssh_detection_model_{time.strftime('%Y%m%d-%H%M%S')}.pt")

            y_true = y_test.int()
            with torch.no_grad():
                y_pred_train_path = (m(X_test).squeeze(1) > 0).int()

            if m.dpa_model:
                out_q = dpa_inference(m, numpy.rint(X_test.numpy() * Q_SCALE))
                y_pred = torch.from_numpy((out_q > DEVICE_THRESHOLD_Q).astype(numpy.int32))
                mismatches = int((y_pred != y_pred_train_path).sum())
                if mismatches:
                    print(f"WARNING: fake-quant forward pass and DPA integer reference disagree on {mismatches} of {len(y_pred)} test flows.")
                print_metrics("All flows (DPA integer inference)", y_true, y_pred)
            else:
                print_metrics("All flows (float inference)", y_true, y_pred_train_path)
            #print_metrics("SSH flows only", y_true[ssh_test], y_pred[ssh_test], telegram_bot=tb)
            #print_metrics("Baseline: port 22 => malicious", y_true, ssh_test.int(), telegram_bot=tb)

            if not args.loop:
                break

            time.sleep(1800)
    if args.model_type == "anomaly_detection":
        raw_data = pandas.read_csv(args.feature_csv)
        training_data = normalize_training_data(raw_data)
        print(training_data.info())

        data = training_data[(~training_data["Label"].str.contains("malicious"))]
        print(data.head())
        x = torch.tensor(data.drop(["Label", "Attack Type"], axis=1).to_numpy(), dtype=torch.float64)
        y = torch.tensor(data.drop(["Label", "Attack Type"], axis=1).to_numpy(), dtype=torch.float64)

        split = int(len(x) * 0.8)
        X_train, X_test = x[:split], x[split:]
        y_train, y_test = y[:split], y[split:]
        print(f"Train: {len(y_train)} samples, Test: {len(y_test)} samples")

        m = AnomalyDetectionNet()
        print(m)
        m.fit(list(zip(X_train, y_train)), batch_size=args.batch_size, epochs=args.epochs, pos_weight=None)

        evil_data = training_data[(training_data["Label"].str.contains("malicious"))]
        x_evil = torch.tensor(evil_data.drop(["Label", "Attack Type"], axis=1).to_numpy(), dtype=torch.float64)
        y_evil = torch.tensor(evil_data.drop(["Label", "Attack Type"], axis=1).to_numpy(), dtype=torch.float64)

        m.eval()
        with torch.no_grad():
            err_benign = torch.mean(torch.abs(m(X_test) - X_test), dim=1)
            err_evil   = torch.mean(torch.abs(m(x_evil) - x_evil), dim=1)
            print(f"Average reconstruction error for benign flows: {(err_benign.mean() * 100):.6f} %")
            print(f"Average reconstruction error for malicious flows: {(err_evil.mean() * 100):.6f} %")

if __name__ == "__main__":
    main()
