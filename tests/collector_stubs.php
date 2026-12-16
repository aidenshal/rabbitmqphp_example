<?php
// Loaded only by the CLI tests with php -n (no real AMQP or HTTPS).
error_reporting(E_ALL);
define('AMQP_EXCLUSIVE',1);
define('AMQP_AUTODELETE',2);
define('AMQP_NOPARAM',0);
class FakeAPI extends ArrayObject {
 public $context;
 private $data='';
 public function stream_open($url,$mode,$options,&$path){
  $this[0]='HTTP/1.1 200 OK';
  $this->data='[{"job_id":1,"business_title":"Test"}]';
  return true;
 }
 public function stream_read($n){$chunk=substr($this->data,0,$n);$this->data=substr($this->data,$n);return $chunk;}
 public function stream_eof(){return $this->data==='';}
 public function stream_stat(){return [];}
 public function stream_set_option($a,$b,$c){return false;}
}
if(in_array('https',stream_get_wrappers(),true))stream_wrapper_unregister('https');
if(!stream_wrapper_register('https',FakeAPI::class))exit(25);
class AMQPConnection {
 function __construct($params) {
  if ($params['vhost'] !== getenv('EXPECTED_VHOST')) exit(97);
 }
 function connect(){if(getenv('TEST_CASE')==='connect')throw new Exception('Mock connection error'); if(getenv('TEST_CASE')==='preview')exit(99);}
 function disconnect(){}
}
class AMQPChannel {}
class AMQPExchange {
 public static $uid;
 function setName($n){}
 function setType($v){}
 function getName(){return 'test';}
 function publish($message,$key,$params,$options){self::$uid=$options['correlation_id'];}
}
class FakeReply {
 function getDeliveryTag(){return 1;}
 function getCorrelationId(){return AMQPExchange::$uid;}
 function getBody(){return json_encode(['ok'=>getenv('TEST_CASE')!=='rejected','processed'=>1]);}
}
class AMQPQueue {
 function setFlags($flags){}
 function declareQueue(){}
 function setName($name){}
 function getName(){return 'mock';}
 function ack($id){}
 function bind($exchange,$key){}
 function consume($callback){
  if(getenv('TEST_CASE')==='timeout')throw new Exception('Consumer timeout exceed');
  $callback(new FakeReply());
 }
}
